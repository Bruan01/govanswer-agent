"""Compare production PostgreSQL retrieval modes on scoped, unreviewed development probes."""

from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
from statistics import median
from time import perf_counter

from govanswer.retrieval.postgres import PostgresCorpus, connection_string

ROOT = Path(__file__).resolve().parents[1]
PROBES = ROOT / "data/foshan/hybrid-probes.jsonl"
MODES = ("bm25", "vector", "hybrid")


def validate(probes, sources):
    ids = set()
    scopes = {(region, topic) for region, topics in sources.values() for topic in topics}
    for row in probes:
        key, target = row["id"], row["candidate"]
        scope = row["region"], row["topic"]
        if key in ids or not row["query"].strip():
            raise ValueError(f"{key} 编号重复或问题为空")
        ids.add(key)
        if row["group"] in ("faq", "material"):
            region, topics = sources.get(target, (None, ()))
            if region != row["region"] or row["topic"] not in topics:
                raise ValueError(f"{key} 候选来源缺失或范围变化，请检查完整导出版本")
        elif (row["group"] not in ("unrelated", "uncovered") or target is not None
              or (scope in scopes) != (row["group"] == "unrelated")):
            raise ValueError(f"{key} 对照组的地区或事项覆盖已改变")


def replay(corpus, probes, sources):
    validate(probes, sources)
    # Only the selected scope and question reach the retriever.
    for n, row in enumerate(probes):
        for mode in MODES[n % 3:] + MODES[:n % 3]:
            start = perf_counter()
            hits, _ = corpus.ranked_search(row["topic"], row["query"], row["region"], mode=mode)
            elapsed = (perf_counter() - start) * 1000
            found = [hit.source_id for hit in hits]
            for source_id in found:
                region, topics = sources[source_id]
                if region != row["region"] or row["topic"] not in topics:
                    raise ValueError(f'{row["id"]} 返回越界来源 {source_id}')
            target = row["candidate"]
            rank = found.index(target) + 1 if target in found else None
            yield dict(id=row["id"], group=row["group"], mode=mode, rank=rank, found=found,
                       chunks=[h.chunk_id for h in hits], ms=round(elapsed, 2))


def summarize(results):
    groups = defaultdict(list)
    for row in results:
        groups[row["group"], row["mode"]].append(row)
    for (group, mode), rows in sorted(groups.items()):
        n = len(rows)
        ranks = [r["rank"] for r in rows if r["rank"]]
        if group in ("unrelated", "uncovered"):
            score = f'有返回 {sum(bool(r["found"]) for r in rows)}/{n}'
        else:
            score = f'首位 {ranks.count(1)}/{n} 前三 {len(ranks)}/{n}'
        print(f'{group:10} {mode:7} {score} 中位耗时 {median(r["ms"] for r in rows):.1f} ms')


def main():
    probes = [json.loads(line) for line in PROBES.read_text(encoding="utf8").splitlines()]
    dsn = connection_string(ROOT / "var")
    if not dsn:
        raise SystemExit("请先配置 PostgreSQL 并用 --vectors 导入完整快照。")
    with closing(PostgresCorpus(dsn, ROOT / "var")) as corpus:
        if not corpus.stats()["hybrid"]:
            raise SystemExit("需启用本地向量模型和混合索引。")
        with corpus.connection() as db:
            sources = {r["id"]: (r["region_code"], r["topics"]) for r in db.execute(
                "SELECT id,region_code,topics FROM govanswer.sources WHERE status='reference' AND chunks>0"
            )}
        results = list(replay(corpus, probes, sources))
    out = ROOT / "var/foshan/hybrid-predictions.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in results), encoding="utf8")
    print("已指定地区与事项。候选来源未经人工复核，仅供开发对照。")
    summarize(results)
    print(out)


if __name__ == "__main__":
    main()
