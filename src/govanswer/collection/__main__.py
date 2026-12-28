"""Run with PYTHONPATH=src python3 -m govanswer.collection."""

import argparse
import csv
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from .records import guide_family, iso, links, make_article
from .sources import (
    DEFAULT,
    SEED,
    SEEDS,
    Client,
    check,
    classify,
    connect,
    discover,
    dump,
    sha,
)


def detail_for(c, code, region, mid):
    try:
        data = c.guide(code, region, mid)
        return data, "live", [c.evidence[-1]]
    except ValueError as e:
        if not str(e).startswith("离线缺少请求"):
            raise
    s = SEEDS[mid]
    if code == s["service_code"]:
        raw = (SEED / s["source_json"]).read_bytes()
        data = json.loads(raw)
        check(sha(raw) == s["source_json_sha256"], "试点快照校验失败")
        return data, "pilot", []
    return None, None, []


def collect(c, limit, details=False):
    guides, cards = discover(c)
    chosen = [v for k, v in cards.items() if classify(k, v["name"])]
    groups = []
    deferred = []
    errors = []
    cached = Client(c.db, hours=c.hours, offline=True)
    n = 0
    # Retain existing parents before admitting new records when a stage is full.
    priority = {
        k: i
        for i, (k,) in enumerate(
            c.db.execute("SELECT id FROM current WHERE kind IN ('article','guide') ORDER BY rowid")
        )
    }
    queue = [("gd_" + code, (code, r, m)) for code, (r, m) in guides.items()]
    queue.extend(
        ("fs_" + x["kcode"], x)
        for x in sorted(chosen, key=lambda x: (x["updateTime"], x["kcode"]), reverse=True)
    )
    queue.sort(key=lambda x: priority.get(x[0], len(priority)))
    for index, (key, obj) in enumerate(queue):
        if n >= limit:
            deferred.extend(k for k, _ in queue[index:])
            break
        if key.startswith("gd_"):
            code, region, mid = obj
            pdf = c.pdf(code)
            ref = c.evidence[-1]
            try:
                d, origin, refs = detail_for(c if details else cached, code, region, mid)
            except RuntimeError as exc:
                if "Empty reply" not in str(exc) and "(52)" not in str(exc):
                    raise
                errors.append(str(exc))
                details = False
                d, origin, refs = detail_for(cached, code, region, mid)
            batch = guide_family(code, region, mid, pdf, [ref] + refs, d, origin)
        else:
            info, faq, att = c.article(obj["kcode"])
            batch = make_article(obj, info, faq, att, c.evidence[-3:])
        if n + len(batch) > limit:
            deferred.append(key)
            # Cache this one complete family and stop instead of repeatedly overfetching.
            deferred.extend(k for k, _ in queue[index + 1 :])
            break
        groups.append(batch)
        n += len(batch)
    return [x for group in groups for x in group], dict(
        candidate_guides=len(guides),
        catalog_articles=len(cards),
        candidate_articles=len(chosen),
        deferred=deferred,
        detail_errors=errors,
    )


def init(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS current(
        id TEXT PRIMARY KEY, kind TEXT, digest TEXT, data TEXT);
      CREATE TABLE IF NOT EXISTS history(
        id TEXT, digest TEXT, seen_at TEXT, data TEXT, PRIMARY KEY(id,digest));
      CREATE TABLE IF NOT EXISTS runs(
        run INTEGER PRIMARY KEY, stamp TEXT, stats TEXT);
    """)


def save(db, rows, stats, archive_missing=False):
    old = dict(db.execute("SELECT id,digest FROM current"))
    ids = {r["id"] for r in rows}
    check(len(ids) == len(rows) and ids, "空结果或重复主键，保留原有批次")
    check(all(r.get("parent_id", r["id"]) in ids for r in rows), "子记录缺少父记录")
    check(
        not (set(stats.get("deferred", [])) & set(old)), "上限不足以容纳已采集的完整事项，请提高 --limit"
    )
    stats.update(
        new=len(ids - set(old)),
        changed=sum(r["id"] in old and old[r["id"]] != r["content_sha256"] for r in rows),
        missing=sorted(set(old) - ids),
        total=len(rows),
    )
    stats["unchanged"] = len(rows) - stats["new"] - stats["changed"]
    # Don't silently unpublish records after catalogue drift, deletion or a partial response.
    if stats["missing"] and not archive_missing:
        raise ValueError("检测到历史记录缺失，已保留上一版，需核对 " + dump(stats["missing"][:8]))
    with db:
        # Only explicitly confirmed disappearances leave the current view. History is immutable.
        db.executemany("DELETE FROM current WHERE id=?", [(k,) for k in stats["missing"]])
        for r in rows:
            data = dump(r)
            db.execute(
                "INSERT OR IGNORE INTO history VALUES(?,?,?,?)",
                (r["id"], r["content_sha256"], r["verified_at"], data),
            )
            db.execute(
                """INSERT INTO current VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                          digest=excluded.digest,data=excluded.data""",
                (r["id"], r["kind"], r["content_sha256"], data),
            )
        db.execute("INSERT INTO runs(stamp,stats) VALUES(?,?)", (iso(time.time()), dump(stats)))


def write(path, body):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(body, encoding="utf8")
    tmp.replace(path)


def export(db, folder, rows, stats):
    folder.mkdir(exist_ok=True)
    relations = list(links(rows))
    buf = io.StringIO()
    if relations:
        writer = csv.DictWriter(buf, fieldnames=relations[0].keys())
        writer.writeheader()
        for row in relations:
            writer.writerow(
                {
                    k: "'" + v
                    if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@"))
                    else v
                    for k, v in row.items()
                }
            )
    write(folder / "links.csv", "\ufeff" + buf.getvalue())
    grouped = defaultdict(list)
    by_topic = defaultdict(Counter)
    for r in rows:
        grouped[r["kind"]].append(r)
        for mid in r["topic_ids"]:
            by_topic[mid][r["kind"]] += 1
        if r["kind"] == "guide":
            pdf = folder / (r["id"] + ".pdf")
            raw = zlib.decompress(
                db.execute("SELECT body FROM blobs WHERE digest=?", (r["raw_sha256"][0],)).fetchone()[0]
            )
            check(sha(raw) == r["raw_sha256"][0], "PDF 校验失败")
            if not pdf.exists() or sha(pdf.read_bytes()) != r["raw_sha256"][0]:
                pdf.write_bytes(raw)
    for kind in ["guide", "material", "article", "faq"]:
        write(folder / (kind + "s.jsonl"), "".join(dump(r) + "\n" for r in grouped[kind]))
    unique = {}
    for r in grouped["faq"]:
        h = sha(dump([r["question"], r["answer"]]).encode())
        entry = unique.setdefault(
            h, dict(id="qa_" + h, question=r["question"], answer=r["answer"], sources=[])
        )
        entry["sources"].append(
            {
                k: r[k]
                for k in ("id", "region_code", "topic_ids", "parent_id", "usage", "quality_flags", "url")
            }
        )
    write(folder / "faq_unique.jsonl", "".join(dump(v) + "\n" for v in unique.values()))
    # Each alias keeps its own scope. A question may occur under several regional guides.
    qa_csv = io.StringIO()
    w = csv.writer(qa_csv)
    w.writerow(
        [
            "区域",
            "事项分类",
            "关联层级",
            "知识标题",
            "问题",
            "回答",
            "问答更新时间",
            "适用性",
            "问答来源",
            "指南来源",
            "质量标记",
        ]
    )
    by_code = defaultdict(list)
    for link in relations:
        by_code[link["kcode"]].append(link)
    for r in grouped["faq"]:
        candidates = by_code[r["kcode"]]
        values = [
            r["region"],
            "、".join(x["topic"] for x in candidates),
            "、".join(sorted({x["relation"] for x in candidates})),
            r["parent_title"],
            r["question"],
            r["answer"],
            r["source_updated_at"],
            r["usage"],
            r["url"],
            " ".join(x["guide_url"] for x in candidates if x["guide_url"]),
            ",".join(r["quality_flags"]),
        ]
        w.writerow(
            [
                "'" + x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
                for x in values
            ]
        )
    write(folder / "faq_review.csv", "\ufeff" + qa_csv.getvalue())
    stats.update(
        counts={k: len(v) for k, v in grouped.items()},
        faq_unique=len(unique),
        attachments=sum(len(r["attachments"]) for r in grouped["article"]),
        links=Counter(x["relation"] for x in relations),
        articles_by_link=Counter(x["relation"] for x in {i["kcode"]: i for i in relations}.values()),
        by_topic=by_topic,
        regions=Counter(r["region_code"] for r in rows),
        detail_origin=Counter(r.get("detail_origin") or "pdf_only" for r in grouped["guide"]),
        usage=Counter(r["usage"] for r in rows),
        quality=Counter(x for r in rows for x in r["quality_flags"]),
        first_verified=min(x["verified_at"] for x in rows),
        last_verified=max(x["verified_at"] for x in rows),
    )
    write(
        folder / "summary.json", json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    )


def main():
    parser = argparse.ArgumentParser(description="佛山 12 类事项采集，按完整来源分批")
    parser.add_argument("--directory", type=Path, default=DEFAULT)
    parser.add_argument("--limit", type=int, default=1000, help="当前库累计上限，含材料与 FAQ")
    parser.add_argument("--hours", type=float, default=24, help="缓存小时数，0 强制重新核实")
    parser.add_argument("--offline", action="store_true", help="仅从本地快照重建")
    parser.add_argument("--details", action="store_true", help="额外请求省站 JSON，空响应时保留 PDF")
    parser.add_argument(
        "--archive-missing", action="store_true", help="经核对后，将本次目录缺少的旧记录转入历史"
    )
    args = parser.parse_args()
    if args.limit < 1 or args.hours < 0:
        parser.error("上限必须为正数，缓存时长须非负")
    os.umask(0o077)
    db = connect(args.directory)
    try:
        init(db)
        c = Client(db, args.hours, args.offline)
        rows, stats = collect(c, args.limit, args.details)
        if not args.offline and not args.details:
            stats["json_mode"] = "cache_or_pilot"
        stats.update(limit=args.limit, network_requests=c.network, cache_hits=c.hits)
        if args.archive_missing:
            check(not stats["deferred"], "归档前须完成当前范围的全量核对")
        save(db, rows, stats, args.archive_missing)
        export(db, args.directory / "export", rows, stats)
        print(dump({k: v for k, v in stats.items() if k not in ("by_topic", "deferred")}))
        print("待续", len(stats["deferred"]), "输出", args.directory / "export")
    except (
        RuntimeError,
        ValueError,
        KeyError,
        sqlite3.Error,
        subprocess.SubprocessError,
        OSError,
    ) as exc:
        print("采集中止，已缓存的有效响应可复用。", exc, file=sys.stderr)
        return 1
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
