"""Build traceable records. Scope and document identity are deliberately separate."""

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin

from .sources import REGIONS, ROOT, SEEDS, check, classify, dump, sha

FIELDS = json.loads((ROOT / "docs/foshan-source-map.json").read_text(encoding="utf8"))[
    "guide_raw_fields"
]
TZ = timezone(timedelta(hours=8))


def iso(stamp):
    return datetime.fromtimestamp(stamp, TZ).isoformat(timespec="seconds")


class Content(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.images = []
        self.hidden = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = True
        if tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")
        if tag in ("th", "td"):
            self.parts.append(" | ")
        if tag == "img":
            a = dict(attrs)
            self.images.append(a.get("src") or "")
            self.parts.append("[图片：" + (a.get("alt") or "见原文") + "]")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def content(raw, flags):
    p = Content()
    p.feed(raw or "")
    p.close()
    if p.images:
        flags.add("image_review")
    return "\n".join(s for s in (" ".join(line.split()) for line in "".join(p.parts).splitlines()) if s)


def record(key, kind, region, mids, title, url, date, flags, evidence, **data):
    if not date:
        flags.add("date_missing")
    elif date[:10] > iso(min(s for _, s, _ in evidence))[:10]:
        flags.add("future_date")
    check(title.strip() and data["text"].strip(), "正文或标题为空 " + key)
    row = dict(
        id=key,
        kind=kind,
        region_code=region,
        region=REGIONS[region] if region == "440600" else "佛山市" + REGIONS[region],
        topic_ids=mids,
        title=title,
        url=url,
        updated=(date or "")[:10],
        source_updated_at=date,
        quality_flags=sorted(flags),
        **data,
    )
    row["content_sha256"] = sha(
        dump(
            {
                k: v
                for k, v in row.items()
                if k
                not in ("updated", "source_updated_at", "quality_flags", "list_updated_at", "created_at")
            }
        ).encode()
    )
    row["usage"] = (
        "hold"
        if flags
        & {
            "inactive",
            "version_conflict",
            "future_date",
            "expiry_review",
            "material_mismatch",
            "missing_section",
        }
        else ("event_specific" if flags & {"historical_event", "event_date_boundary"} else "reference")
    )
    row["verified_at"] = iso(min(s for _, s, _ in evidence))
    row["raw_sha256"] = [h for _, _, h in evidence]
    return row


def project(path, row):
    projected = {}
    for names in FIELDS[path].values():
        for name in names:
            if name in ("FORM_GUID", "EXAMPLE_GUID"):
                projected[name] = [
                    {"name": v.get("ATTACHNAME"), "url": v.get("FILEPATH")}
                    for v in row.get(name) or []
                    if (v.get("FILEPATH") or "").startswith("https://static.gdzwfw.gov.cn/")
                ]
            else:
                projected[name] = row.get(name)
    return projected


def make_guide(code, region, mid, d, evidence):
    item = d["AUDIT_ITEM"]
    flags = set()
    fields = {
        "item": project("AUDIT_ITEM", item),
        "extra": project("AUDIT_ITEM_EXTEND", d["AUDIT_ITEM_EXTEND"]),
    }
    for name, k in [
        ("materials", "AUDIT_MATERIAL"),
        ("windows", "AUDIT_CATALOG_LOBBY"),
        ("fees", "AUDIT_CHARGE"),
        ("results", "AUDIT_ITEM_RESULT"),
        ("steps", "AUDIT_ITEM_FLOWSHEET"),
    ]:
        fields[name] = [project(k + "[]", v) for v in d[k]]
    fields["laws"] = [project("AUDIT_ITEM.LAW[]", v) for v in item["LAW"] or []]
    if item["TASK_STATE_TEXT"] != "在用":
        flags.add("inactive")
    if not item["ACCEPT_CONDITION"] or not fields["materials"] or not fields["laws"]:
        flags.add("missing_section")
    if any(d.get(k) for k in ["AUDIT_QA", "AUDIT_MATERIAL_CONDITION", "AUDIT_ITEM_CONDITION"]):
        flags.add("extra_sections_check_raw")
    if any(
        n in (item["ACCEPT_CONDITION"] or "") for k, n in REGIONS.items() if k not in (region, "440600")
    ):
        flags.add("region_clause")
    title = item["TASK_NAME"] + ("（" + item["YW_NAME"] + "）" if item.get("YW_NAME") else "")
    text = [
        title,
        item["DEPT_NAME"],
        item["SERVE_TYPE_TEXT"],
        "受理条件",
        item["ACCEPT_CONDITION"],
        "申请材料",
    ]
    for m in fields["materials"]:
        text.append(
            " ".join(
                dict.fromkeys(
                    m[k]
                    for k in [
                        "MATERIAL_NAME",
                        "IS_NEED_TEXT",
                        "ACCEPT_STAND",
                        "FILL_EXPLIAN",
                        "FILE_EXPLIAN",
                        "MATERIALNECESSITYDESC",
                        "REMARK",
                    ]
                    if m[k]
                )
            )
        )
    text.extend(
        [
            "办理方式",
            item["HANDLE_TYPE_TEXT"],
            item["WSBLLC"],
            item["CKBLLC"],
            item["CRBJSXSM"],
            item["FDBLSXSM"],
            "是否收费 " + str(item["IS_FEE_TEXT"]),
        ]
    )
    for step in fields["steps"]:
        if "未开放档案" in str(step):
            flags.add("template_review")
            step["excluded_from_text"] = True
    if region == "440607" and code == SEEDS[mid]["service_code"]:
        if str(item["TASK_VERSION"]) != SEEDS[mid]["version"]:
            flags.add("pilot_version_changed")
    return record(
        "gd_" + code,
        "guide",
        region,
        [mid],
        title,
        "https://www.gdzwfw.gov.cn/portal/v2/guide/" + code,
        item.get("VERSION_DATE") or item["PUBLISHDATE"],
        flags,
        evidence,
        service_code=code,
        version=str(item["TASK_VERSION"]),
        published_at=item["PUBLISHDATE"],
        fields=fields,
        text="\n".join(x for x in text if x),
    )


def make_article(listing, info, faq, att, evidence):
    code, title = listing["kcode"], info["name"]
    scope = classify(code, title)
    check(scope and scope == classify(code, listing["name"]), "目录和详情不符 " + code)
    region, mids = scope
    flags = set()
    if len(mids) > 1 or ("指南" in title and "社保卡" in title) or "就业登记手续" in title:
        flags.add("scope_review")
    if REGIONS[region] not in title:
        flags.add("region_inferred")
    if info["updateTime"] and info["createTime"]:
        delta = datetime.fromisoformat(info["createTime"]) - datetime.fromisoformat(info["updateTime"])
        if delta > timedelta(minutes=1):
            flags.add("timestamp_order")
    if (listing["updateTime"] or "")[:10] != (info["updateTime"] or "")[:10]:
        flags.add("list_date_differs")
    if "2025年12月31日" in title:
        flags.add("historical_event")
    if "2026年1月1日" in title:
        flags.add("event_date_boundary")
    files = []
    for a in att:
        url = urljoin("https://www.foshan.gov.cn/", a["serverFilePath"] or "")
        if not url.startswith("https://www.foshan.gov.cn/sysfile/"):
            flags.add("attachment_review")
            url = None
        files.append(dict(id=a["id"], name=a["name"], url=url, updated=a["updateTime"]))
    url = "https://www.foshan.gov.cn/zsk/?kCode=" + code
    body = content(info["publicContent"], flags)
    notice = re.search(r"发布时间\s*(\d{4})年(\d{1,2})月(\d{1,2})日.{0,100}?有效期(\d+)年", body, re.S)
    if notice:
        year, month, day, years = map(int, notice.groups())
        if datetime.now(TZ).date() >= datetime(year + years, month, day, tzinfo=TZ).date():
            flags.add("expiry_review")
    parent = record(
        "fs_" + code,
        "article",
        region,
        mids,
        title,
        url,
        info["updateTime"],
        flags,
        evidence,
        kcode=code,
        text=body,
        attachments=files,
        faq_count=len(faq),
        list_updated_at=listing["updateTime"],
        created_at=info["createTime"],
    )
    rows = [parent]
    for q in faq:
        qflags = flags - {"image_review"}
        question = content(q["question"], qflags)
        answer = content(q["answer"], qflags)
        check(question and answer and q["id"], "问答缺失 " + code)
        rows.append(
            record(
                "faq_" + code + "_" + q["id"],
                "faq",
                region,
                mids,
                question,
                url,
                q["updateTime"],
                qflags,
                evidence,
                kcode=code,
                parent_id=parent["id"],
                parent_title=title,
                question=question,
                answer=answer,
                text=question + "\n" + answer,
                order=q["orderNum"],
            )
        )
    check(len({r["id"] for r in rows}) == len(rows), "重复问答编号 " + code)
    return rows


def links(rows):
    guides = defaultdict(list)
    for g in rows:
        if g["kind"] == "guide" and g["usage"] != "hold":
            guides[g["topic_ids"][0], g["region_code"]].append(g)
    for a in rows:
        if a["kind"] != "article":
            continue
        for mid in a["topic_ids"]:
            gs = guides[mid, a["region_code"]]
            review = bool({"region_inferred", "scope_review"} & set(a["quality_flags"]))
            status = "review" if review or len(gs) > 1 else "same_region"
            if not gs:
                gs = guides[mid, "440600"]
                status = "city_reference" if gs else "topic_only"
            for g in gs or [None]:
                yield dict(
                    topic_id=mid,
                    topic=SEEDS[mid]["title"],
                    region=REGIONS[a["region_code"]],
                    relation=status,
                    usage=a["usage"],
                    kcode=a["kcode"],
                    article=a["title"],
                    faq_count=a["faq_count"],
                    article_url=a["url"],
                    article_updated=a["updated"],
                    guide_id=g["id"] if g else "",
                    guide_version=g["version"] if g else "",
                    guide_url=g["url"] if g else "",
                    flags=",".join(a["quality_flags"]),
                )


def pdf_sections(text):
    """Poppler raw output preserves column reading order on the provincial template."""
    text = re.sub(r"广东政务服务网\n\d+\n下载日期[:：] *[0-9-]+\s*", "\n", text)
    text = text.replace("\x0c", "\n").replace("\ue61c", "")
    text = re.sub(r"\n+", "\n", text)
    check("序号 材料名称" in text and "收费项目信息" in text, "无法定位材料表")
    table = (
        text.split("序号 材料名称", 1)[1].split("收费项目信息", 1)[0].split("说明： 已关联电子证照")[0]
    )
    blocks = re.split(r"(?m)^(\d{1,2}) +(?=[^：\n]{1,120})", table)
    items = []
    for seq, block in zip(blocks[1::2], blocks[2::2]):
        m = re.search(r"原件：(\d+)\s*复印件：(\d+)", block)
        need = re.search(r"(非必要|必要|容缺后补|支持容缺处理)\s*其他要求", block)
        check(m and need and int(seq) == len(items) + 1, "材料表结构异常 " + seq)
        name = (
            re.sub(r"\s", "", block[: m.start()])
            .split("法律法规名称：")[0]
            .split("已关联电子证照")[0]
            .split("该材料免提交")[0]
        )
        check(name and len(name) < 500, "异常材料名")
        items.append(
            dict(
                name=name,
                position=int(seq),
                originals=int(m[1]),
                copies=int(m[2]),
                necessity_raw=need[1],
                text=block.strip(),
            )
        )
    check(len(items) == table.count("原件：") and items, "材料表数量不一致")
    return text, items


def guide_family(code, region, mid, pdf, evidence, detail=None, detail_origin=None):
    version, raw = pdf
    text, items = pdf_sections(raw)
    title = SEEDS[mid]["title"]
    flags = set()
    version_match = False
    if "未开放档案" in text:
        flags.add("template_review")
    if mid == "FS-012" and "高明区" in text and region != "440608":
        flags.add("region_clause")
    if detail:
        version_match = str(detail["AUDIT_ITEM"]["TASK_VERSION"]) == version
        if not version_match:
            flags.add("version_conflict")
    if version_match:
        guide = make_guide(code, region, mid, detail, evidence)
        flags.update(guide["quality_flags"])
        if detail_origin == "pilot":
            flags.add("prior_json_same_version")
        names = {re.sub(r"\s", "", x["MATERIAL_NAME"]) for x in guide["fields"]["materials"]}
        if names != {x["name"] for x in items} or len(items) != len(guide["fields"]["materials"]):
            flags.add("material_mismatch")
    else:
        flags.add("pdf_only")
        guide = record(
            "gd_" + code,
            "guide",
            region,
            [mid],
            title,
            "https://www.gdzwfw.gov.cn/portal/v2/guide/" + code,
            None,
            flags,
            evidence,
            service_code=code,
            version=version,
            published_at=None,
            text=text,
        )
        flags.update(guide["quality_flags"])
    guide.update(
        pdf_url=evidence[0][0],
        pdf_text=text,
        quality_flags=sorted(flags),
        detail_origin=detail_origin if version_match else None,
        material_count=len(items),
    )
    if flags & {"version_conflict", "material_mismatch"}:
        guide["usage"] = "hold"
    if detail_origin == "pilot" and version_match:
        guide["supplement"] = {
            k: SEEDS[mid][k] for k in ("source_json", "source_json_sha256", "collected_at")
        }
    # The ID remains stable when an optional structured supplement is available.
    guide["content_sha256"] = sha(dump([version, text, guide.get("fields")]).encode())
    rows = [guide]
    for m in items:
        name = m.pop("name")
        key = "mat_" + code + "_" + sha(name.encode())[:20]
        rows.append(
            record(
                key,
                "material",
                region,
                [mid],
                name,
                guide["url"],
                guide["source_updated_at"],
                set(flags),
                evidence,
                version=version,
                parent_id=guide["id"],
                service_code=code,
                **m,
            )
        )
    check(len(rows) == len({r["id"] for r in rows}), "材料同名需复核 " + code)
    return rows
