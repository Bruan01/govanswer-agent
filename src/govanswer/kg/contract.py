"""Version 1 rule adapter for the two pinned Foshan pilot guides."""

from functools import lru_cache
from importlib.resources import files
import json
import re

from .query import KnowledgeGraph


SNAPSHOT_ID = "foshan-week1-20261221"
REGION_CODE = "440607"
CONDITION_STATE = {"satisfied": "met", "violated": "not_met", "unknown": "unknown"}
MATERIAL_STATE = {"required": "required", "not_needed": "not_required", "confirm": "pending"}
ELIGIBILITY_STATE = {"eligible": "met", "not_eligible": "not_met", "unknown": "unknown"}
MATERIAL_GOALS = {
    ("FS-001", "delegate_materials"): {"MAT-FS-001-07", "MAT-FS-001-09"},
    ("FS-001", "payment"): {"MAT-FS-001-02", "MAT-FS-001-06"},
    ("FS-001", "proof"): {"MAT-FS-001-04", "MAT-FS-001-05"},
    ("FS-002", "paternity"): {"MAT-FS-002-04"},
}


@lru_cache(maxsize=1)
def _resources():
    source = files("govanswer").joinpath("data").joinpath("pilot.jsonl")
    guides = {row["id"]: row for row in map(json.loads, source.read_text(encoding="utf-8").splitlines())}
    return KnowledgeGraph.load(), guides


def _lines_source(guide, section, first, last):
    return {
        "source_id": f"{guide['id']}@{guide['version']}:L{first}-L{last}",
        "matter_id": guide["id"],
        "guide_version": str(guide["version"]),
        "section": section,
        "line_start": first,
        "line_end": last,
        "text": "\n".join(guide["text"].splitlines()[first - 1:last]),
        "url": guide["url"],
        "region_code": REGION_CODE,
    }


def _sources(guide, evidence):
    lines = guide["text"].splitlines()
    sources = {}
    for entry in evidence:
        if entry["guide"] != guide["id"] or entry["version"] != str(guide["version"]):
            continue
        if entry["field"] == "AUDIT_ITEM.ACCEPT_CONDITION":
            source = _lines_source(guide, "受理条件", 19, 19)
        else:
            material = re.match(r"AUDIT_MATERIAL\[(\d+)\]\.", entry["field"])
            if not material:
                continue
            heading = "### " + material[1] + ". "
            material_start = lines.index("## 申请材料")
            material_end = next(
                i for i in range(material_start + 1, len(lines)) if lines[i].startswith("## ")
            )
            start = next(i for i in range(material_start + 1, material_end) if lines[i].startswith(heading))
            end = next((i for i in range(start + 1, material_end) if lines[i].startswith("### ")), material_end)
            while not lines[end - 1].strip():
                end -= 1
            quote = "".join(entry["quote"].split())
            match = next(
                (i for i in range(start, end) if quote and quote in "".join(lines[i].split())), None
            )
            # A compound raw field can span multiple rendered lines.
            if match is not None:
                start, end = match, match + 1
            source = _lines_source(guide, "申请材料", start + 1, end)
        sources[source["source_id"]] = source
    return list(sources.values())


def _adapt_facts(matter, original):
    facts = dict(original)
    if matter == "FS-002" and "application_actor" in facts:
        actor = facts.pop("application_actor")
        if "birth_application_actor" in facts and facts["birth_application_actor"] != actor:
            raise ValueError("办理人字段值冲突")
        facts["birth_application_actor"] = actor
    if matter == "FS-002" and "has_authorization" in facts:
        value = facts.pop("has_authorization")
        if value is not None and type(value) is not bool:
            raise ValueError("has_authorization 必须是布尔值或缺失")
    if matter == "FS-001" and "last_insured_region" in facts:
        value = facts.pop("last_insured_region")
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError("last_insured_region 必须是非空字符串或缺失")
    return facts


def _guide_answer(matter, goal, guide, facts, response):
    if goal == "method":
        source = _lines_source(guide, "基础信息", 9, 9)
    elif matter == "FS-001":
        source = _lines_source(guide, "受理条件", 19, 19)
        if not facts.get("last_insured_region"):
            response["missing_facts"].append({
                "field": "last_insured_region", "affects": ["location"],
                "reason": "应向最后参保地社会保险经办机构申请", "sources": [source],
            })
            response["status"] = "needs_facts"
            return response
    else:
        source = _lines_source(guide, "办理地点与时间", 104, 104)
    response["statements"] = [{"text": source["text"], "sources": [source]}]
    return response


def evaluate_case(request):
    """Evaluate a single pinned case without mutating the supplied conversation facts."""
    if not isinstance(request, dict):
        return {"status": "error", "error": {"code": "invalid_request", "message": "需要请求对象"}}
    graph, guides = _resources()
    matter = request.get("matter_id")
    guide = guides.get(matter) if isinstance(matter, str) else None
    goal = request.get("goal")
    response = {
        "status": "ok", "matter_id": matter, "guide_version": request.get("guide_version"),
        "eligibility": "not_applicable", "conditions": [], "materials": [],
        "missing_facts": [], "knowledge_gaps": [],
    }
    if (
        request.get("api_version") != "1" or request.get("snapshot_id") != SNAPSHOT_ID
        or request.get("region_code") != REGION_CODE or not isinstance(goal, str)
        or not isinstance(request.get("facts"), dict)
    ):
        response.update(status="error", error={"code": "invalid_request", "message": "请核对接口版本、快照、区划、目标及事实"})
        return response
    if guide is None or (goal not in {"eligibility", "materials", "method", "location"} and (matter, goal) not in MATERIAL_GOALS):
        response["status"] = "unsupported"
        return response
    if str(request.get("guide_version")) != str(guide["version"]):
        response.update(status="error", error={"code": "guide_version_mismatch", "message": "指南版本与现有快照不一致"})
        return response

    facts = request["facts"]
    try:
        result = graph.evaluate(matter, _adapt_facts(matter, facts))
    except ValueError as exc:
        response.update(status="error", error={"code": "invalid_facts", "message": str(exc)})
        return response
    if goal in {"method", "location"}:
        return _guide_answer(matter, goal, guide, facts, response)

    chosen = MATERIAL_GOALS.get((matter, goal))
    if goal == "eligibility":
        response["eligibility"] = ELIGIBILITY_STATE[result["eligibility"]]
        conditions = [row for row in result["conditions"] if row["kind"] == "eligibility"]
        relevant = {row["id"] for row in conditions} if result["eligibility"] == "unknown" else set()
        materials = []
    else:
        materials = [row for row in result["materials"] if chosen is None or row["id"] in chosen]
        ids = {rule["id"] for row in materials for rule in row["triggers"]}
        conditions = [row for row in result["conditions"] if row["id"] in ids]
        relevant = {rule["id"] for row in materials if row["status"] == "confirm" for rule in row["triggers"]}

    by_id = {}
    for row in conditions:
        item = {"id": row["id"], "name": row["label"], "state": CONDITION_STATE[row["status"]],
                "rule_ids": [row["id"]], "sources": _sources(guide, row["evidence"])}
        by_id[row["id"]] = item
        response["conditions"].append(item)
    for row in materials:
        response["materials"].append({
            "id": row["id"], "name": row["name"], "state": MATERIAL_STATE[row["status"]],
            "rule_ids": [rule["id"] for rule in row["triggers"]], "sources": _sources(guide, row["evidence"]),
        })
    for missing in result["missing_facts"]:
        affects = [rule for rule in missing["because"] if rule in relevant]
        if not affects:
            continue
        field = {"birth_application_actor": "application_actor", "insurance_year_met": "insurance_months"}.get(
            missing["key"], missing["key"],
        )
        sources = {source["source_id"]: source for rule in affects for source in by_id[rule]["sources"]}
        response["missing_facts"].append({
            "field": field, "affects": affects, "reason": "；".join(by_id[rule]["name"] for rule in affects),
            "sources": list(sources.values()),
        })

    if (
        matter == "FS-002" and goal == "materials"
        and facts.get("application_actor", facts.get("birth_application_actor")) in {"father", "delegate"}
        and facts.get("has_authorization") is False
    ):
        response["knowledge_gaps"].append({
            "code": "authorization_alternative_unknown", "description": "指南未说明无法提供母亲委托书时的替代方式",
            "sources": [_lines_source(guide, "申请材料", 53, 57)],
        })
    if matter == "FS-001" and goal == "materials" and facts.get("is_veteran") is True:
        response["knowledge_gaps"].append({
            "code": "veteran_material_conditions_unknown", "description": "指南未列明整组退役军人材料的触发条件",
            "sources": [_lines_source(guide, "申请材料", 82, 86)],
        })
    if response["knowledge_gaps"]:
        response["status"] = "knowledge_gap"
    elif response["missing_facts"]:
        response["status"] = "needs_facts"
    return response
