"""Public catalogue clients with validated, resumable responses."""

import csv
import hashlib
import json
import re
import sqlite3
import subprocess
import time
import zlib
from pathlib import Path
from urllib.parse import urlencode

GD = "https://www.gdzwfw.gov.cn/portal/api/v2/"
FS = "https://www.foshan.gov.cn/nfwsearch/knowledgeClassify/"
REGIONS = dict(
    zip(
        "440600 440604 440605 440606 440607 440608".split(),
        "佛山市 禅城区 南海区 顺德区 三水区 高明区".split(),
    )
)
ROOT = Path(__file__).resolve().parents[3]
SEED = ROOT / "data/foshan-week1"
DEFAULT = ROOT / "var/foshan"
# A small, explicit topical scope. The source catalogues return fuzzy matches.
WORDS = [
    "失业保险金",
    "出生医学证明",
    "社会保障卡",
    "居民身份证",
    "港澳台居民居住证",
    "婚姻登记证",
    "生育津贴",
    "灵活就业社保补贴",
    "就业登记",
    "稳定居住就业",
]
EXTRA = [
    "社保卡",
    "身份证补领",
    "首次申领",
    "出生证",
    "补领结婚证",
    "灵活就业社会保险补贴",
    "市外迁入",
    "稳定居住",
    "港澳台居民",
]
with (SEED / "manifest.csv").open(encoding="utf-8-sig") as file:
    SEEDS = {r["id"]: r for r in csv.DictReader(file)}
CATALOG = {
    json.loads((SEED / r["source_json"]).read_bytes())["AUDIT_ITEM"]["CATALOG_CODE"]: mid
    for mid, r in SEEDS.items()
}


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def connect(directory):
    directory.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "crawl.sqlite3", timeout=30)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS cache (
          request TEXT PRIMARY KEY, checked REAL NOT NULL, digest TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS blobs (
          digest TEXT PRIMARY KEY, body BLOB NOT NULL);
    """)
    return db


class Client:
    def __init__(self, db, hours=24, offline=False):
        self.db, self.hours, self.offline = db, hours, offline
        self.network = self.hits = 0
        self.last = 0
        self.seen = set()
        self.evidence = []

    def fetch(self, url, validate, payload=None, decode=json.loads):
        key = url + (" " + dump(payload) if payload else "")
        row = self.db.execute(
            "SELECT checked,digest,body FROM cache JOIN blobs USING(digest) WHERE request=?", (key,)
        ).fetchone()
        if row and (self.offline or key in self.seen or time.time() - row[0] < self.hours * 3600):
            stamp, digest, body = row
            raw = zlib.decompress(body)
            check(sha(raw) == digest, "缓存损坏")
            result = validate(decode(raw))
            self.hits += 1
        else:
            check(not self.offline, "离线缺少请求 " + key)
            cmd = [
                "curl",
                "-q",
                "-sS",
                "--fail",
                "--compressed",
                "--connect-timeout",
                "8",
                "--max-time",
                "30",
                "--max-filesize",
                "16000000",
                url,
            ]
            if payload:
                cmd += ["-H", "Content-Type: application/json;charset=UTF-8", "--data", dump(payload)]
            elif url.startswith(FS):
                cmd += ["-X", "POST"]
            for attempt in range(3):
                time.sleep(max(0, self.last + 1 - time.monotonic()))
                self.last = time.monotonic()
                self.network += 1
                res = subprocess.run(cmd, capture_output=True)
                if not res.returncode:
                    raw = res.stdout
                    result = validate(decode(raw))
                    break
                error = res.stderr.decode(errors="replace")
                if attempt == 2 or re.search(r"\b(40[0134]|429)\b", error) or res.returncode in (6, 52):
                    raise RuntimeError(error.strip())
                time.sleep(3 * (2**attempt))
            stamp, digest = time.time(), sha(raw)
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO blobs VALUES(?,?)", (digest, zlib.compress(raw)))
                self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?)", (key, stamp, digest))
        self.seen.add(key)
        self.evidence.append((key, stamp, digest))
        return result

    def search(self, word, region=None):
        size = 50
        rows = {}
        total = None
        pages = set()
        for page in range(1, 101):
            if region:
                args = dict(
                    regionCode=region, page=page, pageSize=size, keyword=word, itemType="", isOnline=""
                )

                def parse(d):
                    check(d["STATUS"]["CODE"] == "0", "省目录返回错误")
                    c = d["CUSTOM"]
                    return int(c["PAGEINFO"]["TOTALNUM"]), c["AUDIT_ITEMLIST"]

                count, items = self.fetch(GD + "search/region/item", parse, args)
            else:
                args = dict(current=page, kname=word, pageSize=size, code="")
                count, items = self.fetch(
                    FS + "getByList?" + urlencode(args), lambda d: (int(d["count"]), public(d, list))
                )
            if total is None:
                total = count
            check(total == count and isinstance(items, list), "目录变化，需重新刷新 " + word)
            signature = sha(dump(items).encode())
            check(signature not in pages, "目录返回重复页 " + word)
            pages.add(signature)
            previous = len(rows)
            for index, r in enumerate(items):
                # The province counts rows including repeated group keys.
                key = (page, index) if region else r["kcode"]
                rows[key] = r
            if len(rows) == total:
                return list(rows.values())
            check(
                previous < len(rows) and len(rows) < total,
                f"分页数量不一致 {word} {region} {len(rows)}/{total}",
            )
        raise ValueError("超过分页保护上限")

    def guide(self, code, region, mid):
        check(re.fullmatch("[A-Za-z0-9]+", code), "无效实施编码")

        def parse(d):
            item = d["AUDIT_ITEM"]
            check(
                (item.get("YW_CODE") or item["TASK_CODE"]) == code
                and item["AREACODE"] == region
                and CATALOG[item["CATALOG_CODE"]] == mid
                and (mid != "FS-011" or "个人" in (item.get("YW_NAME") or "")),
                "指南身份不一致 " + code,
            )
            check(item["TASK_VERSION"] and item["TASK_NAME"] and item["TASK_STATE_TEXT"], "指南字段缺失")
            for k in ("AUDIT_MATERIAL", "AUDIT_ITEM_FLOWSHEET", "AUDIT_CATALOG_LOBBY"):
                check(isinstance(d[k], list), "指南字段缺失 " + k)
            return d

        return self.fetch(GD + "item-event/getAuditItemDetailCur?TASK_CODE=" + code, parse)

    def pdf(self, code):
        check(re.fullmatch("[A-Za-z0-9]+", code), "无效编码")

        def parse(raw):
            check(raw.startswith(b"%PDF-"), "非 PDF " + code)
            result = subprocess.run(
                ["pdftotext", "-raw", "-", "-"], input=raw, capture_output=True, check=True, timeout=30
            )
            text = result.stdout.decode()
            found = re.search(r"事项版本[：:]\s*(\d+)", text)
            check(
                found
                and re.search(r"/guide/" + re.escape(code) + r"(?![A-Za-z0-9])", re.sub(r"\s", "", text))
                and "受理条件" in text
                and "序号 材料名称" in text,
                "PDF 信息不全 " + code,
            )
            return found[1], text

        return self.fetch("https://static.gdzwfw.gov.cn/portal/guide-pdf/" + code, parse, decode=bytes)

    def article(self, code):
        check(re.fullmatch("[A-Za-z0-9]+", code), "无效知识编码")

        def parse(d):
            v = public(d, dict)
            check(
                v["kcode"] == code and str(v["delFlag"]) == "0" and v["publicContent"] and v["name"],
                "知识详情缺失或已删除 " + code,
            )
            return v

        def children(d):
            values = public(d, list)
            check(all(v["kcode"] == code for v in values), "子项归属不一致")
            return [v for v in values if str(v["isPublic"]) == "1" and str(v["delFlag"]) == "0"]

        return tuple(
            self.fetch(FS + op + "?kCode=" + code, fn)
            for op, fn in [("getInfo", parse), ("getFaqInfo", children), ("getAttachment", children)]
        )


def public(d, kind):
    check(
        d["result"] is True and str(d["code"]) == "200" and isinstance(d["data"], kind), "佛山返回异常"
    )
    return d["data"]


def flatten(items):
    for x in items:
        yield x
        yield from flatten(x.get("businessItems") or [])


def discover(client):
    articles = {}
    for word in dict.fromkeys(WORDS + EXTRA):
        found = client.search(word)
        articles.update((r["kcode"], r) for r in found)

    guides = {}
    for region in REGIONS:
        for word in WORDS:
            for row in flatten(client.search(word, region)):
                code = row.get("TASK_CODE") or ""
                cat = row.get("CATAID") or code[19:31]
                mid = CATALOG.get(cat)
                if mid and code and (mid != "FS-011" or "个人" in str(row.get("TASK_NAME"))):
                    check(
                        str(row.get("AREACODE") or region) == region
                        and (code not in guides or guides[code] == (region, mid)),
                        "目录区划不一致 " + code,
                    )
                    guides[code] = (region, mid)

    for mid, s in SEEDS.items():
        guides[s["service_code"]] = (s["region_code"], mid)
    return guides, articles


# Reviewed title patterns for this pilot. A cross-topic parent is kept only once.
PATTERNS = {
    "FS-001": r"申领失业保险金（按月领）|失业保险金线上申领|失业保险金申领提醒",
    "FS-002": r"出生医学证明.*(首次签发|的签发|网上申领|领取及保管)",
    "FS-003": r"社保卡办理指南",
    "FS-004": r"申领第二代居民身份证|居民身份证业务和户籍业务",
    "FS-005": r"补领第二代居民身份证|居民身份证业务和户籍业务",
    "FS-006": r"换领、补领港澳台居民居住证",
    "FS-007": r"出生医学证明.*补发",
    "FS-008": r"补领婚姻登记证",
    "FS-009": r"生育津贴申领（|生育津贴待遇规定例解|关于职工生育津贴直接发放",
    "FS-010": r"灵活就业社保补贴(申领|办理指南)",
    "FS-011": r"办理就业登记手续",
    "FS-012": r"稳定居住就业入户",
}
PREFIX = dict(zip(("FS", "CC", "NH", "SD", "SS", "GM"), REGIONS))


def classify(code, title):
    region = PREFIX.get(code[1:3])
    if not region or "涉港澳台" in title:
        return None
    mids = [m for m, p in PATTERNS.items() if re.search(p, title)]
    if not mids:
        return None
    districts = [k for k, v in REGIONS.items() if k != "440600" and v in title]
    check(not districts or districts == [region], "标题与地区不一致 " + title)
    return region, mids
