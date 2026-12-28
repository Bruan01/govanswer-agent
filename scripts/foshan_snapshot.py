"""Publish source metadata and derived facts from a local export, without full text."""

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PHONE = re.compile(r"(?<![A-Za-z0-9])1[3-9]\d{9}(?![A-Za-z0-9])")
MAIL = re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
IDENTITY = re.compile(r"(?<!\d)\d{6}(?:19|20)\d{9}[\dxX](?!\d)")
COMMON = "id kind region region_code topic_ids url usage quality_flags source_updated_at verified_at content_sha256"
EXTRA = {
    "guides": "title service_code pdf_url version published_at detail_origin material_count",
    "articles": "title kcode created_at list_updated_at attachments faq_count",
    "materials": "title parent_id service_code version position necessity_raw copies originals",
    "faqs": "parent_id kcode order parent_title",
    "faq_unique": "sources",
}


def clean(value):
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()}
    if isinstance(value, str):
        value = PHONE.sub("[手机已隐藏]", value)
        value = MAIL.sub("[邮箱已隐藏]", value)
        return IDENTITY.sub("[证件号已隐藏]", value)
    return value


def snapshot(source, dest):
    dest.mkdir(parents=True, exist_ok=False)
    counts = {}
    regions = Counter()
    faq_index = []
    for name, extra in EXTRA.items():
        allowed = set((COMMON + " " + extra).split())
        rows = []
        for line in (source / f"{name}.jsonl").read_text(encoding="utf8").splitlines():
            r = json.loads(line)
            obj = clean({k: v for k, v in r.items() if k in allowed})
            if name == "materials":
                obj["text"] = (
                    f"{obj['region']} {obj['necessity_raw']} "
                    f"原件 {obj['originals']} 复印件 {obj['copies']}"
                )
            elif name == "faqs":
                pair = json.dumps([r["question"], r["answer"]], ensure_ascii=False, separators=(",", ":"))
                obj["group_id"] = "qa_" + hashlib.sha256(pair.encode()).hexdigest()
                faq_index.append(obj)
            elif name == "faq_unique":
                obj = {"id": r["id"], "sources": [ref["id"] for ref in r["sources"]]}
            if name != "faq_unique":
                regions[obj["region_code"]] += 1
            rows.append(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
        counts[name] = len(rows)
        (dest / f"{name}.jsonl").write_bytes(("\n".join(rows) + "\n").encode())
    with (
        (source / "links.csv").open(encoding="utf-8-sig", newline="") as src,
        (dest / "links.csv").open("w", encoding="utf-8-sig", newline="") as out,
    ):
        writer = csv.writer(out, lineterminator="\n")
        for row in csv.reader(src):
            writer.writerow(clean(row))
    with (dest / "faq_index.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["问答编号", "去重分组", "kcode", "区域", "知识标题", "顺序", "问答更新时间", "适用性", "问答来源"])
        for r in faq_index:
            writer.writerow([r[k] for k in (
                "id", "group_id", "kcode", "region", "parent_title", "order", "source_updated_at", "usage", "url"
            )])
    stats = json.loads((source / "summary.json").read_text(encoding="utf8"))
    (dest / "summary.json").write_bytes(
        (
            json.dumps(
                {
                    "snapshot": dest.name,
                    "files": counts,
                    "total": sum(regions.values()),
                    "regions": dict(regions),
                    **{
                        k: stats[k]
                        for k in [
                            "detail_origin",
                            "first_verified",
                            "last_verified",
                            "usage",
                            "quality",
                            "links",
                            "articles_by_link",
                            "attachments",
                            "by_topic",
                        ]
                    },
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n"
        ).encode()
    )
    hashes = [hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name for f in sorted(dest.iterdir())]
    (dest / "SHA256SUMS").write_bytes(("\n".join(hashes) + "\n").encode())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="创建新的来源索引，不覆盖已冻结的数据")
    p.add_argument("destination", type=Path)
    p.add_argument("--source", type=Path, default=ROOT / "var/foshan/export")
    args = p.parse_args()
    snapshot(args.source, args.destination)
