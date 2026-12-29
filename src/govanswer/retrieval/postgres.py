"""PostgreSQL snapshot shared by the admin browser and the scoped BM25 retriever."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict
import json
import os
from pathlib import Path

from ..contracts import Evidence, Reference
from .foshan import EXPORT_FILES, SECTIONS, FoshanCorpus, _rows, expand_query, select_hits
from .knowledge import tokenize


def connection_string(data_dir):
    if os.environ.get("GOVANSWER_RAG_DSN"):
        return os.environ["GOVANSWER_RAG_DSN"]
    secret = Path(data_dir) / "rag_password"
    if secret.exists():
        from psycopg.conninfo import make_conninfo
        return make_conninfo(host="127.0.0.1", port=55432, dbname="govanswer", user="govanswer",
                             password=secret.read_text().strip())
    return None


DDL = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS govanswer;
CREATE TABLE IF NOT EXISTS govanswer.sources (
  id text PRIMARY KEY, kind text NOT NULL, title text NOT NULL, region text NOT NULL,
  region_code text NOT NULL, topics text[] NOT NULL, status text NOT NULL, chunks int NOT NULL,
  verified text, body text NOT NULL, metadata jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS rag_kind ON govanswer.sources(kind,id);
CREATE INDEX IF NOT EXISTS rag_region ON govanswer.sources(region_code,id);
CREATE INDEX IF NOT EXISTS rag_status ON govanswer.sources(status,id);
CREATE INDEX IF NOT EXISTS rag_topics ON govanswer.sources USING gin(topics);
CREATE INDEX IF NOT EXISTS rag_title ON govanswer.sources USING gin(title gin_trgm_ops);
CREATE TABLE IF NOT EXISTS govanswer.passages (
  id text PRIMARY KEY, source_id text NOT NULL REFERENCES govanswer.sources,
  ordinal int NOT NULL, evidence jsonb NOT NULL, UNIQUE(source_id,ordinal)
);
CREATE TABLE IF NOT EXISTS govanswer.terms (
  topic text NOT NULL, region text NOT NULL, term text NOT NULL,
  passage text NOT NULL REFERENCES govanswer.passages, weight double precision NOT NULL,
  PRIMARY KEY(topic,region,term,passage)
);
CREATE TABLE IF NOT EXISTS govanswer.snapshot (
  singleton boolean PRIMARY KEY CHECK(singleton), stats jsonb NOT NULL
);
"""


def import_snapshot(dsn, directory):
    """Build once, then publish all tables in a single transaction."""
    import psycopg
    from psycopg.types.json import Jsonb

    directory = Path(directory)
    if not all((directory / name).is_file() for name in EXPORT_FILES):
        raise ValueError("导出目录必须包含指南、材料、文章和问答四份 JSONL。")
    manifest = directory / "summary.json"
    summary = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
    files = [directory / name for name in EXPORT_FILES]

    def revisions():
        return [(path.stat().st_ino, path.stat().st_mtime_ns) for path in files]

    initial = revisions()
    corpus = FoshanCorpus(directory)
    if not corpus.record_count:
        raise ValueError("导出中没有可供检索的记录。")
    counts = Counter(item.source_id for item in corpus.evidence.values())
    kinds, statuses = Counter(), Counter()
    with psycopg.connect(dsn, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(4816123)")
        cur.execute(DDL)
        for table in ("terms", "passages", "sources", "snapshot"):
            cur.execute("DELETE FROM govanswer." + table)
        with cur.copy("COPY govanswer.sources FROM STDIN") as copy:
            for row in _rows(directory):
                kind, key = row["kind"], row["id"]
                status = row.get("usage", "hold")
                if status == "reference" and not counts[key]:
                    status = "metadata"
                kinds[kind] += 1
                statuses[status] += 1
                metadata = {k: row[k] for k in (
                    "url", "version", "parent_id", "parent_title", "originals", "copies", "necessity_raw",
                    "material_count", "service_code", "faq_count", "quality_flags", "published_at", "updated",
                ) if row.get(k) is not None}
                title = row.get("title") or row.get("parent_title") or key
                copy.write_row((key, kind, title, row["region"], row["region_code"], row["topic_ids"],
                                status, counts[key], row.get("verified_at"), row.get("text") or "", Jsonb(metadata)))
        if revisions() != initial:
            raise ValueError("导出文件在导入期间发生变化，请在采集结束后重试。")
        expected = summary.get("counts") or {k: summary["files"].get(k + "s") for k in SECTIONS
                                             if "files" in summary}
        if (sum(kinds.values()) != summary.get("total", sum(kinds.values()))
                or (expected and kinds != expected) or kinds.keys() != SECTIONS.keys()):
            raise ValueError("导出不完整或数量与 summary.json 不符，已取消导入。")
        with cur.copy("COPY govanswer.passages FROM STDIN") as copy:
            for key, item in corpus.evidence.items():
                copy.write_row((key, item.source_id, int(key.rsplit(":", 1)[1]), Jsonb(asdict(item))))
        scope = defaultdict(list)
        with cur.copy("COPY govanswer.terms FROM STDIN") as copy:
            for (topic, region), index in corpus.indexes.items():
                scope[region].append(topic)
                for doc, freq, length in zip(index.documents, index.counts, index.lengths):
                    for term, n in freq.items():
                        copy.write_row((topic, region, term, doc.id, index.weight(term, n, length)))
        stats = dict(total=sum(kinds.values()), indexed=len(counts), chunks=len(corpus.evidence),
                     kinds=kinds, statuses=statuses, scope=scope)
        cur.execute("INSERT INTO govanswer.snapshot VALUES(true,%s)", (Jsonb(stats),))
        cur.execute("ANALYZE govanswer.terms; ANALYZE govanswer.sources; ANALYZE govanswer.passages")
    return stats


class PostgresCorpus:
    def __init__(self, dsn):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        self._error = psycopg.Error
        self.pool = ConnectionPool(dsn, open=True, min_size=0, max_size=6, timeout=4, max_waiting=16,
                                   kwargs={"row_factory": dict_row, "connect_timeout": 3,
                                           "options": "-c statement_timeout=4000 -c default_transaction_read_only=on"})
        try:
            self.record_count = self.stats()["indexed"]
        except Exception:
            self.close()
            raise

    def close(self):
        self.pool.close()

    @contextmanager
    def connection(self):
        try:
            with self.pool.connection() as conn:
                yield conn
        except self._error:
            raise OSError("请检查 PostgreSQL 服务和 RAG 数据导入状态。") from None

    def stats(self):
        with self.connection() as db:
            row = db.execute("SELECT stats FROM govanswer.snapshot WHERE singleton").fetchone()
            if not row:
                raise OSError("请先导入 RAG 数据。")
            return row["stats"]

    def topics_for_region(self, region):
        scope = self.stats()["scope"]
        if region:
            return frozenset(scope.get(region, ()))
        return frozenset(t for topics in scope.values() for t in topics)

    def covers(self, matter):
        return matter in self.topics_for_region("")

    def search(self, matter, query, region):
        terms = sorted(set(tokenize(expand_query(query))))
        with self.connection() as db:
            rows = db.execute("""
                SELECT p.evidence FROM (
                  SELECT passage, sum(weight) score FROM govanswer.terms
                  WHERE topic=%s AND region=%s AND term=ANY(%s)
                  GROUP BY passage ORDER BY score DESC, passage LIMIT 12
                ) ranked JOIN govanswer.passages p ON ranked.passage=p.id
                ORDER BY ranked.score DESC,p.id
            """, (matter, region, terms)).fetchall()
        hits = []
        for row in rows:
            item = row["evidence"]
            if item["lines"]:
                item["lines"] = Reference(**item["lines"])
            hits.append(Evidence(**item))
        return select_hits(matter, hits)

    def page(self, *, after="", q="", kind="", region="", status="", topic="", limit=20):
        clauses, args = [], []
        for clause, value in [("id > %s", after), ("kind=%s", kind), ("region_code=%s", region),
                              ("status=%s", status), ("topics @> ARRAY[%s]::text[]", topic)]:
            if value:
                clauses.append(clause)
                args.append(value)
        if q:
            clauses.append("(title ILIKE %s ESCAPE '!' OR id=%s)")
            args.extend(["%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%", q])
        where = " AND ".join(clauses) or "true"
        with self.connection() as db:
            rows = db.execute("""
                SELECT id,kind,title,region,topics,status,chunks,verified FROM govanswer.sources
                WHERE """ + where + " ORDER BY id LIMIT %s", (*args, limit+1)).fetchall()
        return {"items": rows[:limit], "next": rows[limit-1]["id"] if len(rows) > limit else None}

    def detail(self, key, page, body_page=1):
        with self.connection() as db:
            return db.execute("""
                SELECT s.id,kind,title,region,topics,status,chunks,verified,metadata,
                  substring(body FROM %s FOR 1200) AS preview,length(body) AS size,
                  ceil(length(body)/1200.0)::int AS pages,p.evidence
                FROM govanswer.sources s LEFT JOIN govanswer.passages p
                ON p.source_id=s.id AND p.ordinal=%s WHERE s.id=%s
            """, (1 + (body_page-1)*1200, page, key)).fetchone()
