"""Join KG quotations to indexed passages without using rank or material order."""

from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files
import json
import re

from ..retrieval.guides import REGION_CODE, load_pilot_guides
from .contract import _graph, _sources


@lru_cache(maxsize=1)
def link_revision():
    # A new graph or pinned text invalidates previously resolved node / line IDs.
    digest = sha256()
    root = files("govanswer").joinpath("data")
    kg = root.joinpath("kg")
    materials = sorted(kg.joinpath("source").iterdir(), key=lambda p: p.name)
    for path in (kg.joinpath("entities.jsonl"), root.joinpath("pilot.jsonl"), *materials):
        if not path.name.endswith((".json", ".jsonl")):
            continue
        digest.update(path.read_bytes())
    return digest.hexdigest()


def compact(text):
    return "".join(text.split())


def build_links(passages):
    """Yield one verified link per node evidence entry and matching passage."""
    graph = _graph()
    guides = load_pilot_guides()
    materials = {}
    candidates = defaultdict(list)
    for matter, region, kind, pid, hit in passages:
        root = graph.entities.get("M-" + matter)
        if not root or region != REGION_CODE:
            continue
        props = root["properties"]
        code = props["task_code"]
        if (hit["version"] != str(props["version"]) or hit["region"] != "佛山市三水区"
                or hit["url"] != "https://www.gdzwfw.gov.cn/portal/v2/guide/" + code):
            continue
        if kind == "guide" and hit["source_id"] == "gd_" + code:
            # A guide title is metadata shared across sections. Link it once,
            # on the first condition passage, never on a procedural mention.
            if hit.get("section", "").startswith("办事指南 · "):
                if hit["section"] != "办事指南 · 受理条件":
                    continue
                if pid.endswith(":1"):
                    candidates[matter, "AUDIT_ITEM.TASK_NAME"].append((pid, compact(hit["title"])))
            key = ""
        elif kind == "material" and hit["source_id"].startswith("mat_" + code + "_"):
            key = compact(hit["title"])
        else:
            continue
        candidates[matter, key].append((pid, compact(hit["text"])))
    for node in graph.entities.values():
        for ordinal, entry in enumerate(node.get("evidence", ()), 1):
            matter, field = entry["guide"], entry["field"]
            if (matter, "") not in candidates:
                continue
            if str(graph.entities["M-" + matter]["properties"]["version"]) != entry["version"]:
                continue
            key = ""
            match = re.match(r"AUDIT_MATERIAL\[(\d+)\]\.", field)
            if match:
                # Only the graph snapshot uses this ordinal. Exported PDFs can reorder materials.
                if matter not in materials:
                    path = files("govanswer").joinpath("data").joinpath("kg").joinpath("source").joinpath(matter + ".json")
                    materials[matter] = json.loads(path.read_text(encoding="utf-8"))["AUDIT_MATERIAL"]
                i = int(match[1]) - 1
                if not 0 <= i < len(materials[matter]):
                    continue
                key = compact(materials[matter][i]["MATERIAL_NAME"])
                if not key:
                    continue
            elif field == "AUDIT_ITEM.TASK_NAME" and (matter, field) in candidates:
                key = field
            elif field not in ("AUDIT_ITEM.ACCEPT_CONDITION", "AUDIT_ITEM.TASK_NAME"):
                continue
            quote = compact(entry["quote"])
            if not quote:
                continue
            matched = [pid for pid, text in candidates[matter, key] if quote in text]
            if len(matched) != 1:
                continue
            locator = None
            if matter in guides:
                for source in _sources(guides[matter], [entry]):
                    if quote in compact(source["text"]):
                        locator = source["source_id"]
            yield (node["id"], ordinal, matter, entry["version"], field, matched[0], locator)
