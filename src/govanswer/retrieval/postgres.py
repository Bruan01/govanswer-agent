"""PostgreSQL snapshot shared by the admin browser and the scoped hybrid retriever."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
import logging
import os
from pathlib import Path

from ..contracts import Evidence, Reference
from .foshan import discovery_query, diverse_hits
from .foshan import EXPORT_FILES, SECTIONS, FoshanCorpus, _rows, expand_query, scoped_query, select_hits
from .knowledge import tokenize
from .vectors import DIM, IDENTITY, MODEL, Encoder, fuse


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
CREATE TABLE IF NOT EXISTS govanswer.kg_links (
  node_id text NOT NULL, evidence_no int NOT NULL, matter text NOT NULL, version text NOT NULL,
  field text NOT NULL, passage text NOT NULL REFERENCES govanswer.passages, locator text,
  PRIMARY KEY(node_id,evidence_no)
);
CREATE INDEX IF NOT EXISTS kg_passage ON govanswer.kg_links(passage,node_id);
CREATE INDEX IF NOT EXISTS kg_locator ON govanswer.kg_links(locator) WHERE locator IS NOT NULL;
CREATE TABLE IF NOT EXISTS govanswer.terms (
  topic text NOT NULL, region text NOT NULL, term text NOT NULL,
  passage text NOT NULL REFERENCES govanswer.passages, weight double precision NOT NULL,
  PRIMARY KEY(topic,region,term,passage)
);
CREATE TABLE IF NOT EXISTS govanswer.snapshot (
  singleton boolean PRIMARY KEY CHECK(singleton), stats jsonb NOT NULL
);
"""


def _write_links(cur):
    from ..kg.links import build_links, link_revision

    cur.execute("""
        SELECT unnest(s.topics),s.region_code,s.kind,p.id,p.evidence
        FROM govanswer.sources s JOIN govanswer.passages p ON p.source_id=s.id
        WHERE s.status='reference' AND s.kind IN ('guide','material')
          AND s.region_code='440607' AND s.id=p.evidence->>'source_id'
          AND s.metadata->>'version'=p.evidence->>'version'
          AND s.metadata->>'url'=p.evidence->>'url'
    """)
    links = list(build_links(cur))
    with cur.copy("COPY govanswer.kg_links FROM STDIN") as copy:
        for link in links:
            copy.write_row(link)
    return dict(links=len(links), linked_nodes=len({row[0] for row in links}),
                linked_chunks=len({row[5] for row in links}), graph_revision=link_revision())


def refresh_links(dsn):
    """Upgrade existing snapshots in place without replacing their indexed sources."""
    import psycopg
    from psycopg.types.json import Jsonb

    with psycopg.connect(dsn, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(4816123)")
        cur.execute(DDL)
        cur.execute("DELETE FROM govanswer.kg_links")
        stats = _write_links(cur)
        cur.execute("UPDATE govanswer.snapshot SET stats=stats || %s WHERE singleton", (Jsonb(stats),))
        if cur.rowcount != 1:
            raise ValueError("请先导入 RAG 快照。")
    return stats


def import_snapshot(dsn, directory, *, encoder=None):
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
    vectors = encoder.passages(corpus.evidence) if encoder else {}
    if encoder and vectors.keys() != corpus.evidence.keys():
        raise ValueError("向量未覆盖全部检索片段。")
    counts = Counter(item.source_id for item in corpus.evidence.values())
    kinds, statuses = Counter(), Counter()
    with psycopg.connect(dsn, connect_timeout=5) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(4816123)")
        cur.execute(DDL)
        for table in ("kg_links", "terms", "passages", "sources", "snapshot"):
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
        if vectors:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS govanswer.embeddings (
                    passage text PRIMARY KEY REFERENCES govanswer.passages ON DELETE CASCADE,
                    embedding vector({DIM}) NOT NULL
                )
            """)
            with cur.copy("COPY govanswer.embeddings FROM STDIN") as copy:
                for pair in vectors.items():
                    copy.write_row(pair)
            cur.execute("ANALYZE govanswer.embeddings")
        scope = defaultdict(list)
        with cur.copy("COPY govanswer.terms FROM STDIN") as copy:
            for (topic, region), index in corpus.indexes.items():
                scope[region].append(topic)
                for doc, freq, length in zip(index.documents, index.counts, index.lengths):
                    for term, n in freq.items():
                        copy.write_row((topic, region, term, doc.id, index.weight(term, n, length)))
        stats = dict(total=sum(kinds.values()), indexed=len(counts), chunks=len(corpus.evidence),
                     kinds=kinds, statuses=statuses, scope=scope,
                     **_write_links(cur))
        stats.update(vectors=len(vectors), chunking="sections-v1")
        if vectors:
            stats.update(encoder=IDENTITY, model=MODEL, dimensions=DIM)
        cur.execute("INSERT INTO govanswer.snapshot VALUES(true,%s)", (Jsonb(stats),))
        cur.execute("ANALYZE govanswer.terms; ANALYZE govanswer.sources; ANALYZE govanswer.passages")
    return stats


class PostgresCorpus:
    def __init__(self, dsn, data_dir="var"):
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        self._error = psycopg.Error
        self.pool = ConnectionPool(dsn, open=True, min_size=0, max_size=6, timeout=4, max_waiting=16,
                                   kwargs={"row_factory": dict_row, "connect_timeout": 3,
                                           "options": "-c statement_timeout=4000 -c default_transaction_read_only=on"})
        try:
            from ..kg.links import link_revision
            self.revision = link_revision()
            self.encoder = None
            stats = self.stats()
            if stats.get("vectors") and stats.get("encoder") == IDENTITY:
                try:
                    self.encoder = Encoder(data_dir)
                except (ValueError, OSError) as exc:
                    logging.warning("向量检索未启用，使用 BM25。%s", exc)
            self.record_count = stats["indexed"]
            self.has_links = stats.get("graph_revision") == self.revision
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
            stats = row["stats"]
            if stats.get("graph_revision") != self.revision:
                for name in ("links", "linked_nodes", "linked_chunks"):
                    stats.pop(name, None)
            stats["hybrid"] = bool(self.encoder and stats.get("encoder") == IDENTITY)
            return stats

    def catalog(self, region):
        with self.connection() as db:
            rows = db.execute("""
                SELECT DISTINCT ON (topic) topic, title FROM govanswer.sources, unnest(topics) AS topic
                WHERE status='reference' AND (%s='' OR region_code=%s)
                ORDER BY topic, (kind='guide') DESC, id
            """, (region, region)).fetchall()
        return {row["topic"]: row["title"] for row in rows}

    def topics_for_region(self, region):
        scope = self.stats()["scope"]
        if region:
            return frozenset(scope.get(region, ()))
        return frozenset(t for topics in scope.values() for t in topics)

    def covers(self, matter):
        return matter in self.topics_for_region("")

    def links(self, *, node=None, ordinal=None, passage=None, locators=()):
        """Only expose links validated against the graph used by this process."""
        if not self.has_links:
            return []
        if node:
            clause, args = "l.node_id=%s AND l.evidence_no=%s", (node, ordinal)
        elif passage:
            clause, args = "l.passage=%s", (passage,)
        elif locators:
            clause, args = "l.locator=ANY(%s)", (list(locators),)
        else:
            return []
        with self.connection() as db:
            return db.execute("""
                SELECT l.*,p.ordinal AS page,p.source_id,s.title FROM govanswer.kg_links l
                JOIN govanswer.passages p ON p.id=l.passage
                JOIN govanswer.sources s ON s.id=p.source_id
                WHERE s.status='reference' AND
                (SELECT stats->>'graph_revision' FROM govanswer.snapshot WHERE singleton)=%s
                AND """ + clause + " ORDER BY l.node_id,l.evidence_no", (self.revision, *args)).fetchall()

    def annotate(self, evidence, nodes=None):
        """Retain exact pinned quotes. An unmatched reference never borrows a nearby hit."""
        from .guides import load_pilot_guides, source_at

        lookup = defaultdict(list)
        for link in self.links(locators=[hit.source_id for hit in evidence if hit.source_id]):
            lookup[link["locator"]].append(link)
        result = []
        for hit in evidence:
            guide = load_pilot_guides().get(hit.matter)
            pinned = source_at(guide, hit.lines.start, hit.lines.end) if guide and hit.lines else None
            if not pinned or (hit.source_id, hit.version, hit.text, hit.url, hit.region) != (
                    pinned["source_id"], pinned["guide_version"], pinned["text"], pinned["url"], guide["region"]):
                result.append(hit)
                continue
            rows = lookup[hit.source_id]
            if nodes is not None:
                rows = [row for row in rows if row["node_id"] in nodes.get(hit.lines, ())]
            passages = {row["passage"] for row in rows}
            if len(passages) == 1:
                hit = replace(hit, chunk_id=passages.pop(), kg_nodes=tuple(sorted({r["node_id"] for r in rows})))
            result.append(hit)
        return tuple(result)

    def search(self, matter, query, region):
        return self.ranked_search(matter, query, region)[0]

    def suggest_topics(self, query, region=""):
        """Use semantic neighbours for planning only, never as cited evidence."""
        if not self.encoder:
            return ()
        vector = self.encoder.query(query)
        with self.connection() as db:
            rows = db.execute("""
                SELECT topic, max(1 - (v.embedding <=> %s::vector)) AS similarity
                FROM govanswer.embeddings v JOIN govanswer.passages p ON p.id=v.passage
                JOIN govanswer.sources s ON s.id=p.source_id CROSS JOIN unnest(s.topics) AS topic
                WHERE s.status='reference' AND (%s='' OR s.region_code=%s)
                AND (SELECT stats->>'encoder' FROM govanswer.snapshot WHERE singleton)=%s
                GROUP BY topic ORDER BY similarity DESC, topic LIMIT 5
            """, (vector, region, region, IDENTITY)).fetchall()
        return tuple(r["topic"] for r in rows if r["similarity"] >= 0.5)

    def discover(self, query, region=""):
        return self._rank(None, query, region, "auto")[0]

    def ranked_search(self, matter, query, region, *, mode="auto"):
        if not matter or not region:
            return (), {}
        return self._rank(matter, query, region, mode)

    def _rank(self, matter, query, region, mode):
        if mode not in ("auto", "bm25", "vector", "hybrid"):
            raise ValueError("检索模式无效。")
        if mode in ("hybrid", "vector") and not self.encoder:
            raise ValueError("本地向量检索未启用。")
        query = scoped_query(query, region)
        discovery = matter is None
        terms = sorted(set(tokenize(discovery_query(query) if discovery else expand_query(query))))
        if not query.strip() or (not terms and (discovery or not self.encoder)):
            return (), {}
        vector = self.encoder.query(query) if self.encoder and mode != "bm25" else None
        with self.connection() as db:
            # Both ranks and the citations must refer to one published snapshot.
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            if vector:
                current = db.execute("SELECT stats->>'encoder' AS encoder FROM govanswer.snapshot WHERE singleton").fetchone()
                if not current or current["encoder"] != IDENTITY:
                    if mode != "auto":
                        raise ValueError("向量索引已变化，请重新加载。")
                    vector = None
            lexical = []
            if discovery and mode != "vector":
                lexical = db.execute("""
                    SELECT passage AS id, sum(w) score, count(*) matches FROM (
                        SELECT passage, term, max(weight) w FROM govanswer.terms
                        WHERE (%s='' OR region=%s) AND term=ANY(%s)
                        GROUP BY passage, term
                    ) terms GROUP BY passage ORDER BY score DESC, passage LIMIT 100
                """, (region, region, terms)).fetchall()
            elif mode != "vector":
                lexical = db.execute("""
                    SELECT passage AS id, sum(weight) score, count(*) matches FROM govanswer.terms
                    WHERE topic=%s AND region=%s AND term=ANY(%s)
                    GROUP BY passage ORDER BY score DESC, passage LIMIT 12
                """, (matter, region, terms)).fetchall()
            semantic = []
            if vector:
                semantic = db.execute("""
                    SELECT v.passage AS id, s.kind, 1 - (v.embedding <=> %s::vector) AS score
                    FROM govanswer.embeddings v JOIN govanswer.passages p ON p.id=v.passage
                    JOIN govanswer.sources s ON s.id=p.source_id
                    WHERE s.status='reference' AND (%s='' OR s.region_code=%s)
                    AND (%s OR s.topics @> ARRAY[%s]::text[])
                    ORDER BY score DESC,v.passage LIMIT %s
                """, (vector, region, region, discovery, matter, 100 if discovery else 12)).fetchall()
                semantic = [r for r in semantic if r["score"] >= 0.5]
            # A single shared bigram is weak evidence for a long, unrelated
            # question if the semantic channel also found nothing.
            if vector and not semantic and len(terms) >= 6 and not any(r["matches"] > 1 for r in lexical):
                return (), {}
            ids = fuse(lexical, semantic)
            if not ids:
                return (), {}
            rows = db.execute("""
                SELECT p.id,p.evidence,s.topics FROM govanswer.passages p
                JOIN govanswer.sources s ON s.id=p.source_id
                WHERE p.id=ANY(%s) AND s.status='reference'
                ORDER BY array_position(%s::text[],p.id)
            """, (ids, ids)).fetchall()
            nodes = defaultdict(list)
            if rows and self.has_links and not discovery:
                for link in db.execute("""
                    SELECT DISTINCT passage,node_id FROM govanswer.kg_links
                    WHERE matter=%s AND passage=ANY(%s)
                    AND (SELECT stats->>'graph_revision' FROM govanswer.snapshot WHERE singleton)=%s
                    ORDER BY passage,node_id
                """, (matter, [row["id"] for row in rows], self.revision)):
                    nodes[link["passage"]].append(link["node_id"])
        hits = []
        for row in rows:
            item = row["evidence"]
            if item["lines"]:
                item["lines"] = Reference(**item["lines"])
            item.update(chunk_id=row["id"], kg_nodes=tuple(nodes[row["id"]]))
            hits.append(Evidence(**item))
        if discovery:
            return diverse_hits(discovery_query(query), zip(hits, (row["topics"] for row in rows))), {}
        ranks = defaultdict(dict)
        for name, ranking in (("bm25", lexical), ("cosine", semantic)):
            for rank, row in enumerate(ranking, 1):
                ranks[row["id"]][name] = {"rank": rank, "score": round(row["score"], 4)}
        return select_hits(matter, hits), ranks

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
                  ceil(length(body)/1200.0)::int AS pages,p.id AS passage,p.evidence
                FROM govanswer.sources s LEFT JOIN govanswer.passages p
                ON p.source_id=s.id AND p.ordinal=%s WHERE s.id=%s
            """, (1 + (body_page-1)*1200, page, key)).fetchone()
