"""Read scoped, citable reference fields from the graph without classifying an applicant."""

from functools import lru_cache
from importlib.resources import files
import json
import re

from ..contracts import Evidence
from ..retrieval.guides import REGION_CODE
from ..retrieval.knowledge import tokenize
from .contract import _graph


@lru_cache(maxsize=12)
def _raw(matter):
    path = files("govanswer").joinpath("data").joinpath("kg").joinpath("source").joinpath(matter + ".json")
    return json.loads(path.read_text(encoding="utf-8"))


def graph_references(matter, region, query, goal=None):
    graph = _graph()
    root = graph.entities.get("M-" + matter)
    if not root or region != REGION_CODE:
        return ()
    raw = _raw(matter)
    item = raw["AUDIT_ITEM"]
    props = root["properties"]
    code, version = props["task_code"], str(props["version"])
    if (str(item["AREACODE"]), item["TASK_CODE"], str(item["TASK_VERSION"])) != (region, code, version):
        return ()
    hits = []

    def add(section, key, text, nodes):
        if not text or not str(text).strip():
            return
        hits.append(Evidence(matter, version, "https://www.gdzwfw.gov.cn/portal/v2/guide/" + code,
                             section, None, str(text), title=root["label"], region="佛山市三水区",
                             source_id=f"{matter}@{version}:{key}", kg_nodes=tuple(nodes)))

    if re.search(r"多久|几天|多长时间|时限|工作日|办结", query):
        if item.get("PROMISE_TYPE_TEXT") and str(props.get("promise_days")) == str(item.get("PROMISE_DAY")):
            add("承诺办结时限（" + item["PROMISE_TYPE_TEXT"] + "）", "AUDIT_ITEM.PROMISE_DAY",
                item.get("PROMISE_DAY"), [root["id"]])
    if re.search(r"费用|多少钱|收费|免费|工本费", query):
        add("是否收费", "AUDIT_ITEM.IS_FEE_TEXT", item.get("IS_FEE_TEXT"), [root["id"]])
    if goal == "method" or re.search(r"网上|窗口|线上|渠道|如何办理|怎么办", query):
        add("办理方式", "AUDIT_ITEM.HANDLE_TYPE_TEXT", item.get("HANDLE_TYPE_TEXT"), [root["id"]])
    if goal == "location" or re.search(r"哪里办|去哪|经办机构|哪个部门", query):
        add("实施部门", "AUDIT_ITEM.DEPT_NAME", item.get("DEPT_NAME"), [root["id"]])
    if goal == "materials" or re.search(r"材料|证件|原件|复印件|几份|提交|带什么", query):
        tokens = set(tokenize(query))
        materials = graph.materials_for_matter(matter)
        materials.sort(key=lambda node: -len(tokens.intersection(tokenize(node["label"]))))
        for node in materials[:3]:
            i = node["properties"]["ordinal"]
            if not 1 <= i <= len(raw["AUDIT_MATERIAL"]):
                continue
            name = raw["AUDIT_MATERIAL"][i - 1].get("MATERIAL_NAME")
            if name and name == node["properties"]["name"]:
                add("材料名称（适用情形需核实）", f"AUDIT_MATERIAL[{i}].MATERIAL_NAME", name, [node["id"]])
    if not hits or goal == "eligibility" or re.search(r"条件|资格|能否|能不能", query):
        nodes = [n["id"] for n in graph.conditions_for_matter(matter)
                 if n["properties"]["kind"] == "eligibility"]
        add("受理条件", "AUDIT_ITEM.ACCEPT_CONDITION", item.get("ACCEPT_CONDITION"), nodes or [root["id"]])
    return tuple(hits[:5])


def discover_graph(query, region, goal=None):
    """Search graph matter labels independently of the dialogue classifier."""
    from ..retrieval.foshan import discovery_query

    if region and region != REGION_CODE:
        return ()
    terms = set(tokenize(discovery_query(query)))
    ranked = []
    for node in _graph().entities.values():
        if node["type"] != "Matter":
            continue
        label = set(tokenize(node["label"]))
        common = terms & label
        if len(common) >= 2 or common & {"失业", "补贴", "生育"}:
            ranked.append((len(common) / len(label), node["properties"]["guide"]))
    return tuple(hit for _, matter in sorted(ranked, reverse=True)[:4]
                 for hit in graph_references(matter, REGION_CODE, query, goal)[:2])
