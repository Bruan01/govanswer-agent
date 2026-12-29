"""Split the export at source boundaries. Only verbatim spans become evidence."""

import re

from ..contracts import Reference

LIMIT = 400
ARTICLE_HEADING = re.compile(r"^(?:[一二三四五六七八九十]+、|情形[（(]).{1,40}$")
GUIDE_HEADINGS = {"受理条件", "办理方式", "网上办理流程", "线下办理流程"}
STOP = {"申请材料", "材料清单", "办理流程", "收费项目信息", "设定依据", "法律救济", "办理窗口", "咨询方式与监督方式"}


def _sections(row, lines):
    kind = row["kind"]
    flags = row.get("quality_flags") or []
    section = "" if kind == "guide" else kind
    start = 0
    for i, raw in enumerate(lines):
        label = raw.strip()
        if kind == "guide":
            if label in GUIDE_HEADINGS:
                new = label if label == "受理条件" or "template_review" not in flags else ""
            elif label in STOP:
                new = ""
            elif "pdf_only" not in flags and label.startswith(("承诺自受理", "法定自受理", "是否收费 ")):
                new = "时限与收费"
            else:
                continue
        elif kind == "article" and ARTICLE_HEADING.match(label):
            new = label
        else:
            continue
        if new == section:
            continue
        if section:
            yield section, start, i
        section, start = new, i
    if section:
        yield section, start, len(lines)


def _pieces(text):
    """Prefer paragraph and sentence ends. Split a clause only as a last resort."""
    while len(text) > LIMIT:
        window = text[:LIMIT]
        end = LIMIT
        for marks in ("。！？\n", "；，、 "):
            cut = max(window.rfind(mark) for mark in marks) + 1
            if cut >= LIMIT // 2:
                end = cut
                break
        yield text[:end]
        text = text[end:]
    yield text


def passages(row):
    kind = row["kind"]
    text = row.get("text") or ""
    if not text and kind != "guide":
        return
    lines = text.splitlines(keepends=True)
    if kind == "material":
        if text.strip():
            yield f'第 {row["position"]} 项', Reference(1, len(lines)), text.strip()
        return
    if kind == "guide" and not any(s.strip() == "受理条件" for s in lines):
        condition = ((row.get("fields") or {}).get("item") or {}).get("ACCEPT_CONDITION")
        if condition:
            yield "受理条件", Reference(1, 1) if text == condition else None, condition
        elif not row.get("quality_flags") and text.strip() and text.strip() != row["title"]:
            for part in _pieces(text):
                if part.strip():
                    yield "", None, part.strip()
        return
    for label, start, stop in _sections(row, lines):
        section = "" if label == kind else label
        raw = "".join(lines[start:stop])
        if raw.strip() in ("", section, row["title"]):
            continue
        if section == "受理条件" and len(raw.strip()) <= 460:
            yield section, Reference(start + 1, start + len(raw.rstrip().splitlines())), raw.strip()
            continue
        line = start + 1
        for part in _pieces(raw):
            body = part.strip()
            first = line + part[:len(part)-len(part.lstrip())].count("\n")
            if body and not (kind == "guide" and body.isdigit()):
                yield section, Reference(first, first + body.count("\n")), body
            line += part.count("\n")
