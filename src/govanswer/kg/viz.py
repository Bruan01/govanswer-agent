"""Static SVG faceted graph rendering (one diagram per matter + index page).

No third-party dependencies: nodes are laid out in four layers
(Matter -> Condition -> Material / Fact) and emitted as plain SVG.
"""

from __future__ import annotations

import html
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .query import KnowledgeGraph

FONT = "Microsoft YaHei, PingFang SC, SimHei, sans-serif"

STYLE = {
    "matter": {"fill": "#1f3a5f", "stroke": "#1f3a5f", "text": "#ffffff"},
    "eligibility": {"fill": "#dbe8f7", "stroke": "#2a6fb0", "text": "#17324d"},
    "notice": {"fill": "#d9f2ef", "stroke": "#2a9d8f", "text": "#123b36"},
    "material_trigger": {"fill": "#fde8d7", "stroke": "#e07b39", "text": "#5a2c0c"},
    "necessary": {"fill": "#e3f4e8", "stroke": "#2e8b57", "text": "#123b22"},
    "non_necessary": {"fill": "#f2f2f2", "stroke": "#8a8a8a", "text": "#333333"},
    "tolerant": {"fill": "#f1e7fb", "stroke": "#7b4fa8", "text": "#2e184a"},
    "fact": {"fill": "#f7f7f7", "stroke": "#b5b5b5", "text": "#333333"},
}

W = 1240
MARGIN = 24
HEADER = 112
BOTTOM = 52
X = {"matter": 24, "condition": 262, "material": 566, "fact": 922}
NW = {"matter": 190, "condition": 242, "material": 300, "fact": 282}
NH = {"matter": 60, "condition": 44, "material": 54, "fact": 32}
ROW = {"condition": 54, "material": 56, "fact": 40}


def _wrap(text: str, max_units: float, max_lines: int) -> List[str]:
    lines: List[str] = []
    cur = ""
    width = 0.0
    for index, ch in enumerate(text):
        cw = 0.55 if ord(ch) < 128 else 1.0
        if width + cw > max_units and cur:
            if len(lines) + 1 >= max_lines:
                lines.append((cur[:-1] if cur else cur) + "…")
                return lines
            lines.append(cur)
            cur = ""
            width = 0.0
        cur += ch
        width += cw
    if cur:
        lines.append(cur)
    return lines or [""]


def _esc(value: str) -> str:
    return html.escape(str(value), quote=True)


def _node(x: float, y: float, w: float, h: float, style: str, lines: List[str],
          tooltip: str, font_size: int = 11, meta: Optional[str] = None) -> str:
    st = STYLE[style]
    parts = [f'<g><title>{_esc(tooltip)}</title>']
    parts.append(
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="9" ry="9" '
        f'fill="{st["fill"]}" stroke="{st["stroke"]}" stroke-width="1.3"/>'
    )
    line_height = font_size + 3
    if meta:
        total = len(lines) * line_height + 12
        start = y + (h - total) / 2 + font_size
    else:
        total = len(lines) * line_height
        start = y + (h - total) / 2 + font_size
    for i, line in enumerate(lines):
        parts.append(
            f'<text x="{x + w / 2}" y="{start + i * line_height:.1f}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="{font_size}" fill="{st["text"]}">{_esc(line)}</text>'
        )
    if meta:
        parts.append(
            f'<text x="{x + w / 2}" y="{start + len(lines) * line_height:.1f}" text-anchor="middle" '
            f'font-family="{FONT}" font-size="9.5" fill="{st["text"]}" opacity="0.8">{_esc(meta)}</text>'
        )
    parts.append("</g>")
    return "".join(parts)


def _legend() -> str:
    items = [
        ("资格条件", "eligibility"), ("提示条件", "notice"), ("材料触发", "material_trigger"),
        ("必要", "necessary"), ("非必要", "non_necessary"), ("容缺后补", "tolerant"), ("事实字段", "fact"),
    ]
    parts = ['<g font-family="' + FONT + '" font-size="10.5">']
    x = 24.0
    y = 88
    for label, key in items:
        st = STYLE[key]
        parts.append(f'<rect x="{x}" y="{y}" width="13" height="13" rx="3" fill="{st["fill"]}" stroke="{st["stroke"]}"/>')
        parts.append(f'<text x="{x + 18}" y="{y + 10.5}" fill="#333333">{_esc(label)}</text>')
        x += 18 + len(label) * 11 + 18
    parts.append("</g>")
    return "".join(parts)


def _edge(x1: float, y1: float, x2: float, y2: float, color: str, width: float = 1.0,
          dashed: bool = False, opacity: float = 0.8, marker: Optional[str] = None) -> str:
    dx = max(30.0, min(110.0, (x2 - x1) * 0.45))
    d = f"M {x1:.1f} {y1:.1f} C {x1 + dx:.1f} {y1:.1f}, {x2 - dx:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"
    dash = ' stroke-dasharray="4 3"' if dashed else ""
    mark = f' marker-end="url(#{marker})"' if marker else ""
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" '
            f'opacity="{opacity}"{dash}{mark}/>')


def render_matter_svg(kg: KnowledgeGraph, guide: str) -> str:
    matter = kg.entities[f"M-{guide}"]
    conditions = kg.conditions_for_matter(guide)
    materials = kg.materials_for_matter(guide)
    facts = kg.facts_for_matter(guide)

    order = {"eligibility": 0, "notice": 1, "material_trigger": 2}
    conditions = sorted(conditions, key=lambda c: (order.get(c["properties"]["kind"], 9),
                                                   c["properties"]["condition_id"]))
    fact_keys = [fact["key"] for fact in facts]
    fact_names = {fact["key"]: fact["name"] for fact in facts}

    content = max(len(conditions) * ROW["condition"],
                  len(materials) * ROW["material"],
                  len(fact_keys) * ROW["fact"])
    height = int(HEADER + content + BOTTOM)

    def col_start(count: int, row: float, col_height: float) -> float:
        return HEADER + (content - count * row) / 2

    positions: Dict[str, Tuple[float, float, float, float]] = {}
    # matter node
    matter_lines = _wrap(matter["label"], 12, 2)
    positions[matter["id"]] = (X["matter"], HEADER + content / 2 - NH["matter"] / 2, NW["matter"], NH["matter"])
    # conditions
    cy = col_start(len(conditions), ROW["condition"], content)
    for i, cond in enumerate(conditions):
        y = cy + i * ROW["condition"] + (ROW["condition"] - NH["condition"]) / 2
        positions[cond["id"]] = (X["condition"], y, NW["condition"], NH["condition"])
    # materials
    my = col_start(len(materials), ROW["material"], content)
    for i, mat in enumerate(materials):
        y = my + i * ROW["material"] + (ROW["material"] - NH["material"]) / 2
        positions[mat["id"]] = (X["material"], y, NW["material"], NH["material"])
    # facts
    fy = col_start(len(fact_keys), ROW["fact"], content)
    for i, key in enumerate(fact_keys):
        y = fy + i * ROW["fact"] + (ROW["fact"] - NH["fact"]) / 2
        positions[f"FACT-{key}"] = (X["fact"], y, NW["fact"], NH["fact"])

    def left(node_id: str) -> Tuple[float, float]:
        x, y, w, h = positions[node_id]
        return x, y + h / 2

    def right(node_id: str) -> Tuple[float, float]:
        x, y, w, h = positions[node_id]
        return x + w, y + h / 2

    def top_mid(node_id: str) -> Tuple[float, float]:
        x, y, w, h = positions[node_id]
        return x + w / 2, y

    def bottom_mid(node_id: str) -> Tuple[float, float]:
        x, y, w, h = positions[node_id]
        return x + w / 2, y + h

    edges: List[str] = []

    # matter -> conditions (solid blue)
    for cond in conditions:
        x1, y1 = right(matter["id"])
        x2, y2 = left(cond["id"])
        edges.append(_edge(x1, y1, x2, y2, "#2a6fb0", 1.1, opacity=0.75, marker="arrow-blue"))

    # matter -> materials (dashed light gray; base materials)
    for mat in materials:
        x1, y1 = right(matter["id"])
        x2, y2 = left(mat["id"])
        edges.append(_edge(x1, y1, x2, y2, "#9aa7b4", 0.9, dashed=True, opacity=0.28, marker=None))

    # condition -> fact (thin gray)
    for cond in conditions:
        for rel in kg._out_rels(cond["id"], "USES_FACT"):  # noqa: SLF001 - package-internal renderer
            target = rel["target"]
            if target in positions:
                x1, y1 = right(cond["id"])
                x2, y2 = left(target)
                edges.append(_edge(x1, y1, x2, y2, "#9aa7b4", 0.75, opacity=0.55, marker=None))

    # trigger -> material (orange)
    for cond in conditions:
        if cond["properties"]["kind"] != "material_trigger":
            continue
        for rel in kg._out_rels(cond["id"], "TRIGGERS_MATERIAL"):  # noqa: SLF001
            target = rel["target"]
            if target in positions:
                x1, y1 = right(cond["id"])
                x2, y2 = left(target)
                edges.append(_edge(x1, y1, x2, y2, "#e07b39", 1.25, opacity=0.85, marker="arrow-orange"))

    nodes: List[str] = []
    # matter
    mmeta = f"{guide} · v{matter['properties'].get('version')} · {len(materials)} 材料"
    nodes.append(_node(*positions[matter["id"]], "matter", matter_lines, matter["label"], 12, mmeta))
    # conditions
    for cond in conditions:
        kind = cond["properties"]["kind"]
        style = kind if kind in STYLE else "eligibility"
        lines = _wrap(cond["label"], 20, 2)
        nodes.append(_node(*positions[cond["id"]], style, lines,
                           cond["label"] + "（" + cond["properties"]["condition_id"] + "）", 10.5))
    # materials
    for mat in materials:
        need = mat["properties"].get("need_level") or ""
        style = "necessary" if need == "必要" else ("tolerant" if need == "容缺后补" else "non_necessary")
        triggers = mat["properties"].get("trigger_ids") or []
        meta = need + (f" · 触发 {','.join(triggers)}" if triggers else "")
        lines = _wrap(mat["label"], 26, 2)
        nodes.append(_node(*positions[mat["id"]], style, lines,
                           mat["label"] + f"（{mat['id']}）", 10.5, meta))
    # facts
    for key in fact_keys:
        name = fact_names.get(key, key)
        lines = _wrap(name, 18, 1)
        nodes.append(_node(*positions[f"FACT-{key}"], "fact", lines,
                           f"{name}（{key}）", 10))

    title = f"{guide} {matter['label']}"
    subtitle = (f"v{matter['properties'].get('version')} · {matter['properties'].get('dept_name')} · "
                f"{len(conditions)} 条条件 / {len(materials)} 份材料 / {len(fact_keys)} 个事实字段")

    defs = (
        '<defs>'
        '<marker id="arrow-blue" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#2a6fb0"/></marker>'
        '<marker id="arrow-orange" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        '<path d="M 0 1 L 9 5 L 0 9 z" fill="#e07b39"/></marker>'
        '</defs>'
    )

    note = ("实线：事项→条件；细灰线：条件→事实；橙线：触发条件→材料；虚线：事项→材料（基础材料清单）。"
            "鼠标悬停可看完整名称/说明。")

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{height}" viewBox="0 0 {W} {height}">'
        f'{defs}'
        f'<rect x="0" y="0" width="{W}" height="{height}" fill="#ffffff"/>'
        f'<text x="{MARGIN}" y="36" font-family="{FONT}" font-size="20" font-weight="bold" fill="#17324d">{_esc(title)}</text>'
        f'<text x="{MARGIN}" y="58" font-family="{FONT}" font-size="11.5" fill="#555555">{_esc(subtitle)}</text>'
        f'{_legend()}'
        f'<g>{"".join(edges)}</g>'
        f'<g>{"".join(nodes)}</g>'
        f'<text x="{MARGIN}" y="{height - 24}" font-family="{FONT}" font-size="10.5" fill="#777777">{_esc(note)}</text>'
        f'</svg>'
    )


def _index_html(kg: KnowledgeGraph, guides: List[str]) -> str:
    options = "".join(
        f'<option value="matter-{_esc(guide)}.svg">{_esc(guide)} {_esc(kg.entities[f"M-{guide}"]["label"])}'
        f'（{len(kg.materials_for_matter(guide))} 材料）</option>'
        for guide in guides
    )
    counts = {"matter": 0, "material": 0, "condition": 0, "fact": 0, "legal": 0}
    for entity in kg.entities.values():
        if entity["type"] == "Matter":
            counts["matter"] += 1
        elif entity["type"] == "Material":
            counts["material"] += 1
        elif entity["type"] == "Condition":
            counts["condition"] += 1
        elif entity["type"] == "Fact":
            counts["fact"] += 1
        elif entity["type"] == "LegalBasis":
            counts["legal"] += 1
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>政务知识图谱 · 按事项分面</title>
<style>
  body {{ font-family: {FONT}; margin: 0; background: #f4f7fb; color: #17324d; }}
  header {{ padding: 18px 28px; background: #1f3a5f; color: #fff; }}
  header h1 {{ margin: 0 0 4px; font-size: 20px; }}
  header p {{ margin: 0; font-size: 12px; opacity: .85; }}
  main {{ padding: 18px 24px 36px; }}
  .bar {{ display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }}
  select {{ font-size: 14px; padding: 6px 10px; }}
  .hint {{ font-size: 12px; color: #5b6b7d; }}
  .card {{ background: #fff; border-radius: 10px; padding: 10px; box-shadow: 0 2px 10px rgba(20,40,70,.08); overflow: auto; }}
  .card img {{ max-width: 100%; height: auto; display: block; }}
  .legend {{ margin-top: 10px; font-size: 12px; color: #5b6b7d; line-height: 1.7; }}
</style>
</head>
<body>
<header>
  <h1>政务知识图谱 · 按事项分面</h1>
  <p>12 个事项 · {counts['material']} 份材料 · {counts['condition']} 条条件/触发 · {counts['fact']} 个事实字段 · {counts['legal']} 条法律依据</p>
</header>
<main>
  <div class="bar">
    <label>选择事项：</label>
    <select id="sel" onchange="document.getElementById('view').src=this.value">{options}</select>
    <span class="hint">图谱实体均带原文依据，完整数据见 <code>src/govanswer/data/kg/</code></span>
  </div>
  <div class="card"><img id="view" src="matter-{_esc(guides[0])}.svg" alt="matter graph"></div>
  <div class="legend">
    每张图内已有图例与布局说明；完整名称/字段可在图上悬停查看。PNG 版本在 <code>viz/png/</code>。
  </div>
</main>
</body>
</html>
"""


def generate_visualizations(kg: KnowledgeGraph, out_dir: str, matters: Optional[List[str]] = None) -> Dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    guides = [matter["guide"] for matter in kg.list_matters()]
    if matters:
        selected = []
        for item in matters:
            guide = item if item in guides else kg._resolve_matter(item)  # noqa: SLF001
            selected.append(guide)
        guides = [guide for guide in guides if guide in selected]
    files = []
    for guide in guides:
        svg = render_matter_svg(kg, guide)
        path = out / f"matter-{guide}.svg"
        path.write_text(svg, encoding="utf-8")
        files.append(str(path))
    index_written = None
    if not matters:
        index_path = out / "index.html"
        index_path.write_text(_index_html(kg, guides), encoding="utf-8")
        index_written = str(index_path)
    return {"out_dir": str(out), "files": files, "index": index_written, "count": len(files)}
