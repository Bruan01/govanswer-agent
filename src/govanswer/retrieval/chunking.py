# -*- coding: utf-8 -*-
"""把政务办事指南切成检索用的“小块”（chunk）。

每个块都会带上一套“身份信息”：
  doc_id      事项编号，如 FS-001
  title       事项名称，如 失业保险金申领
  section     大节，如 受理条件 / 申请材料
  subsection  小节，如 “1. 失业保险待遇申请表”（没有就是空串）
  line_start / line_end  这个块在原文 markdown 里的起止行号（从 1 开始）
  text        块正文（原文，不做改写）

两种切分方法：
  fixed_split   固定长度切分：每 300 字一块，相邻块重叠 50 字。
                这就是平时 RAG 项目里最常见的做法，模拟它的问题。
  struct_split  按政务文档结构切分：遇到 ## 大节、### 小节就切，
                一个材料 / 一个流程环节 / 一个办理网点各成一块。
"""

import json
from bisect import bisect_right


def read_guides(path):
    """读 guides.jsonl，返回 [{doc_id, title, text}, ...]。"""
    docs = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            d = json.loads(line)
            docs.append({"doc_id": d["id"], "title": d["title"], "text": d["text"]})
    return docs


def _trim_nonblank(buf):
    """去掉块首尾的空行，返回 (text, line_start, line_end)。"""
    nonblank = [i for i, (_, t) in enumerate(buf) if t.strip()]
    if not nonblank:
        return None
    a, b = nonblank[0], nonblank[-1]
    text = "\n".join(t for _, t in buf[a:b + 1]).strip()
    return text, buf[a][0], buf[b][0]


def struct_split(doc):
    """按 ## 大节、### 小节切分。"""
    lines = doc["text"].splitlines()
    chunks = []
    title = doc["title"]
    section = ""
    subsection = ""
    buf = []

    def flush():
        nonlocal buf
        trimmed = _trim_nonblank(buf)
        if trimmed is not None:
            text, ls, le = trimmed
            chunks.append({
                "doc_id": doc["doc_id"],
                "title": title,
                "section": section,
                "subsection": subsection,
                "line_start": ls,
                "line_end": le,
                "text": text,
            })
        buf = []

    for lineno, line in enumerate(lines, 1):
        if line.startswith("### "):
            flush()
            subsection = line[4:].strip()
        elif line.startswith("## "):
            flush()
            section = line[3:].strip()
            subsection = ""
        elif line.startswith("# "):
            title = line[2:].strip()
        else:
            buf.append((lineno, line))
    flush()
    return chunks


def _line_offsets(full):
    """返回每一行在全文中的起始字符偏移，以及每一行所属的 (section, subsection)。"""
    lines = full.splitlines(keepends=True)
    offsets = []
    pos = 0
    section, subsection = "", ""
    line_sec = {}
    for lineno, raw in enumerate(lines, 1):
        offsets.append(pos)
        pos += len(raw)
        ln = raw.rstrip("\r\n")
        if ln.startswith("### "):
            subsection = ln[4:].strip()
        elif ln.startswith("## "):
            section = ln[3:].strip()
            subsection = ""
        line_sec[lineno] = (section, subsection)
    return offsets, line_sec


def fixed_split(doc, chunk_size=300, overlap=50):
    """固定长度切分：每块 chunk_size 个字符，相邻块重叠 overlap 个字符。

    注意：这里切的是整篇 markdown 原文，不认 ## / ### 结构，
    所以一个块里可能同时有“受理条件”的半句和“申请材料”的半句。
    """
    assert overlap < chunk_size
    full = doc["text"]
    offsets, line_sec = _line_offsets(full)
    total = len(full)
    chunks = []
    start = 0
    while start < total:
        end = min(start + chunk_size, total)
        text = full[start:end]
        ls = bisect_right(offsets, start)          # 起始字符所在行号（1 起）
        le = bisect_right(offsets, end - 1)        # 结束字符所在行号
        section, subsection = line_sec.get(ls, ("", ""))
        chunks.append({
            "doc_id": doc["doc_id"],
            "title": doc["title"],
            "section": section,
            "subsection": subsection,
            "line_start": ls,
            "line_end": le,
            "text": text,
        })
        if end >= total:
            break
        start += chunk_size - overlap
    return chunks


def finalize_chunks(chunks, split_name):
    """给块编上 chunk_id，并生成检索时真正使用的 search_text。

    - 固定切分：只有 事项名称 + 原文（它不知道小标题是什么）
    - 结构切分：事项名称 + 大节 + 小节 + 原文（把标题也当成检索线索）
    """
    out = []
    for i, c in enumerate(chunks, 1):
        c = dict(c)
        c["chunk_id"] = "%s#%s-%03d" % (c["doc_id"], split_name, i)
        if split_name == "fixed":
            parts = [c["title"], c["text"]]
        else:
            parts = [c["title"], c["section"], c["subsection"], c["text"]]
        c["search_text"] = " ".join(p for p in parts if p)
        out.append(c)
    return out
