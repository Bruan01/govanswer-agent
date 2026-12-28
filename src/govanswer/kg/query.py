"""Query and 3-valued condition evaluation over the government knowledge graph."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .build import eval_condition_expr, eval_fact

STATUS_TEXT = {True: "satisfied", False: "violated", None: "unknown"}
STATUS_CN = {"satisfied": "满足", "violated": "不满足", "unknown": "待确认"}
MATERIAL_TEXT = {
    "required": "确定需要",
    "confirm": "待确认",
    "not_needed": "不需要",
}


def _unresolved_facts(expr, facts):
    if eval_fact(expr, facts) is not None:
        return set()
    if expr.get("fact") is not None:
        return {expr["fact"]}
    children = [expr["arg"]] if "arg" in expr else expr.get("args", [])
    return {key for child in children for key in _unresolved_facts(child, facts)}


class KnowledgeGraph:
    def __init__(self, entities: List[Dict[str, Any]], relations: List[Dict[str, Any]],
                 summary: Optional[Dict[str, Any]] = None):
        self.entities = {entity["id"]: entity for entity in entities}
        self.relations = relations
        self.summary = summary or {}
        self._out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        self._in: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for rel in relations:
            self._out.setdefault((rel["source"], rel["type"]), []).append(rel)
            self._in.setdefault((rel["target"], rel["type"]), []).append(rel)
        self._matters: Dict[str, Dict[str, Any]] = {}
        for entity in entities:
            if entity["type"] == "Matter":
                self._matters[entity["properties"]["guide"]] = entity

    # ------------------------------------------------------------------ load
    @classmethod
    def load(cls, kg_dir: Optional[str] = None) -> "KnowledgeGraph":
        base = Path(kg_dir) if kg_dir else Path(__file__).resolve().parent.parent / "data" / "kg"
        if not (base / "entities.jsonl").exists():
            raise FileNotFoundError(
                f"KG not built yet (missing {base / 'entities.jsonl'}); run `govanswer kg build` first"
            )
        entities = [json.loads(line) for line in (base / "entities.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        relations = [json.loads(line) for line in (base / "relations.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
        summary_path = base / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else {}
        return cls(entities, relations, summary)

    # --------------------------------------------------------------- helpers
    def _out_rels(self, source: str, rel_type: str) -> List[Dict[str, Any]]:
        return self._out.get((source, rel_type), [])

    def _in_rels(self, target: str, rel_type: str) -> List[Dict[str, Any]]:
        return self._in.get((target, rel_type), [])

    def _resolve_matter(self, matter: str) -> str:
        if matter in self._matters:
            return matter
        if matter in self.entities and self.entities[matter]["type"] == "Matter":
            return self.entities[matter]["properties"]["guide"]
        for guide, entity in self._matters.items():
            if entity["label"] == matter:
                return guide
        raise ValueError(f"unknown matter: {matter!r}; use one of {sorted(self._matters)}")

    def _conditions(self, guide: str) -> List[Dict[str, Any]]:
        result = []
        for entity in self.entities.values():
            if entity["type"] == "Condition" and entity["properties"].get("guide") == guide:
                result.append(entity)
        result.sort(key=lambda cond: (cond["properties"]["kind"] != "eligibility", cond["properties"]["condition_id"]))
        return result

    def _materials(self, guide: str) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        matter_id = f"M-{guide}"
        result = []
        for rel in self._out_rels(matter_id, "REQUIRES_MATERIAL"):
            result.append((rel, self.entities[rel["target"]]))
        return result

    def _trigger_conditions(self, guide: str, material_id: str) -> List[Dict[str, Any]]:
        result = []
        for rel in self._in_rels(material_id, "TRIGGERS_MATERIAL"):
            cond = self.entities[rel["source"]]
            if cond["properties"].get("kind") == "material_trigger" and cond["properties"].get("guide") == guide:
                result.append(cond)
        result.sort(key=lambda cond: cond["properties"]["condition_id"])
        return result

    def conditions_for_matter(self, matter: str) -> List[Dict[str, Any]]:
        guide = self._resolve_matter(matter)
        return self._conditions(guide)

    def materials_for_matter(self, matter: str) -> List[Dict[str, Any]]:
        guide = self._resolve_matter(matter)
        return [material for _, material in self._materials(guide)]

    def facts_for_matter(self, matter: str) -> List[Dict[str, Any]]:
        guide = self._resolve_matter(matter)
        keys: List[str] = []
        for cond in self._conditions(guide):
            for key in cond["properties"].get("facts", []):
                if key not in keys:
                    keys.append(key)
        if guide == "FS-001":
            keys.insert(0, "insurance_months")
        result = []
        for key in keys:
            fact = self.entities.get(f"FACT-{key}")
            if fact is None:
                continue
            props = dict(fact["properties"])
            props["key"] = key
            result.append(props)
        return result

    def _normalise_facts(self, guide: str, facts: Dict[str, Any]) -> Dict[str, Any]:
        if facts is None:
            facts = {}
        if not isinstance(facts, dict):
            raise ValueError("facts must be a JSON object")
        allowed = {fact["key"]: fact for fact in self.facts_for_matter(guide)}
        clean: Dict[str, Any] = {}
        for key, value in facts.items():
            if key not in allowed:
                raise ValueError(f"unknown fact {key!r} for {guide}; allowed: {sorted(allowed)}")
            if value is None:
                continue
            definition = allowed[key]
            kind = definition["type"]
            if kind == "bool":
                if not isinstance(value, bool):
                    raise ValueError(f"fact {key} must be true/false")
            elif kind == "int":
                if type(value) is not int or value < 0:
                    raise ValueError(f"fact {key} must be a non-negative integer")
            elif kind == "enum":
                values = [choice["value"] for choice in definition.get("choices", [])]
                if value not in values:
                    raise ValueError(f"fact {key} must be one of {values}")
            else:
                raise ValueError(f"unknown fact type for {key}: {kind}")
            clean[key] = value
        return clean

    # --------------------------------------------------------------- evaluate
    def evaluate(self, matter: str, facts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        guide = self._resolve_matter(matter)
        matter_entity = self._matters[guide]
        clean = self._normalise_facts(guide, facts)
        working = dict(clean)
        if guide == "FS-001" and "insurance_months" in clean:
            working["insurance_year_met"] = clean["insurance_months"] >= 12

        conditions = []
        statuses: Dict[str, Any] = {}
        condition_entities = self._conditions(guide)
        for cond in condition_entities:
            cid = cond["properties"]["condition_id"]
            value = eval_fact(cond["properties"]["expr"], working)
            statuses[cid] = value
            conditions.append({
                "id": cid,
                "kind": cond["properties"]["kind"],
                "label": cond["label"],
                "status": STATUS_TEXT[value],
                "status_text": STATUS_CN[STATUS_TEXT[value]],
                "missing_facts": sorted(_unresolved_facts(cond["properties"]["expr"], working)),
                "evidence": cond["evidence"],
            })

        eligibility_value = eval_condition_expr(matter_entity["properties"].get("eligibility") or {}, statuses)
        if eligibility_value is True:
            eligibility = "eligible"
            eligibility_cn = "符合申请条件"
        elif eligibility_value is False:
            eligibility = "not_eligible"
            eligibility_cn = "不符合申请条件"
        else:
            eligibility = "unknown"
            eligibility_cn = "待确认"

        materials = []
        for rel, material in self._materials(guide):
            triggers = self._trigger_conditions(guide, material["id"])
            trigger_results = []
            for trigger in triggers:
                trigger_results.append((trigger, eval_fact(trigger["properties"]["expr"], working)))
            if trigger_results:
                if any(result is True for _, result in trigger_results):
                    status = "required"
                elif any(result is None for _, result in trigger_results):
                    status = "confirm"
                else:
                    status = "not_needed"
                reason_parts = []
                for trigger, result in trigger_results:
                    verdict = {True: "已触发", False: "未触发", None: "待确认"}[result]
                    reason_parts.append(f"{trigger['label']}（{trigger['properties']['condition_id']}：{verdict}）")
                reason = "；".join(reason_parts)
                trigger_details = [
                    {
                        "id": trigger["properties"]["condition_id"],
                        "label": trigger["label"],
                        "status": STATUS_TEXT[result],
                        "status_text": STATUS_CN[STATUS_TEXT[result]],
                    }
                    for trigger, result in trigger_results
                ]
            else:
                need_level = material["properties"].get("need_level")
                if need_level in ("必要", "容缺后补"):
                    status = "required"
                    reason = f"基础材料（{need_level}）"
                else:
                    status = "confirm"
                    reason = "非必要材料，是否需要以窗口要求为准"
                trigger_details = []
            materials.append({
                "id": material["id"],
                "name": material["label"],
                "need_level": material["properties"].get("need_level"),
                "status": status,
                "status_text": MATERIAL_TEXT[status],
                "reason": reason,
                "triggers": trigger_details,
                "evidence": material["evidence"],
            })

        # which facts are missing, and why (eligibility first, then notices/triggers)
        missing: Dict[str, Dict[str, Any]] = {}
        for condition in conditions:
            for key in condition["missing_facts"]:
                entry = missing.setdefault(key, {"because": [], "labels": [], "kinds": []})
                entry["because"].append(condition["id"])
                entry["labels"].append(condition["label"])
                entry["kinds"].append(condition["kind"])
        next_questions = []
        missing_details = []
        fact_defs = {fact["key"]: fact for fact in self.facts_for_matter(guide)}
        for key, entry in missing.items():
            definition = fact_defs.get(key, {})
            question = definition.get("question", f"请提供 {key}")
            missing_details.append({
                "key": key,
                "question": question,
                "type": definition.get("type"),
                "choices": definition.get("choices"),
                "because": entry["because"],
                "because_labels": entry["labels"],
                "because_kinds": sorted(set(entry["kinds"])),
            })
            if question not in next_questions:
                next_questions.append(question)

        notes: List[str] = []
        violated = [c["id"] for c in conditions if c["kind"] == "eligibility" and c["status"] == "violated"]
        if eligibility_value is False and violated:
            notes.append("存在不满足的资格条件（" + "、".join(violated) + "），材料清单仅供参考。")
        if eligibility == "unknown" and not missing:
            notes.append("部分条件无法从原文完全结构化，需人工确认。")
        if any(c["kind"] == "notice" for c in conditions):
            notices = [c for c in conditions if c["kind"] == "notice"]
            for notice in notices:
                notes.append(f"提示：{notice['label']}（{notice['status_text']}）。")

        return {
            "matter": {
                "id": matter_entity["id"],
                "guide": guide,
                "name": matter_entity["label"],
                "version": matter_entity["properties"].get("version"),
                "department": matter_entity["properties"].get("dept_name"),
                "area": matter_entity["properties"].get("area"),
                "handle_types": matter_entity["properties"].get("handle_types", []),
                "promise_days": matter_entity["properties"].get("promise_days"),
                "url": matter_entity["properties"].get("url", ""),
                "evidence": matter_entity["evidence"],
            },
            "input": clean,
            "eligibility": eligibility,
            "eligibility_text": eligibility_cn,
            "conditions": conditions,
            "materials": materials,
            "missing_facts": missing_details,
            "next_questions": next_questions,
            "notes": notes,
        }

    # ------------------------------------------------------------------- diff
    def diff(self, matter: str, before: Optional[Dict[str, Any]] = None,
             after: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        guide = self._resolve_matter(matter)
        before = before or {}
        after = after or {}
        result_before = self.evaluate(guide, before)
        result_after = self.evaluate(guide, after)
        before_by_id = {item["id"]: item for item in result_before["materials"]}
        after_by_id = {item["id"]: item for item in result_after["materials"]}
        changed = []
        added = []
        removed = []
        pending = []
        for material_id in before_by_id:
            old = before_by_id[material_id]
            new = after_by_id.get(material_id)
            if new is None:
                continue
            if old["status"] != new["status"]:
                changed.append({
                    "id": material_id,
                    "name": new["name"],
                    "before": old["status_text"],
                    "after": new["status_text"],
                    "before_status": old["status"],
                    "after_status": new["status"],
                    "reason": new["reason"],
                })
                if old["status"] != "required" and new["status"] == "required":
                    added.append(new["name"])
                if old["status"] == "required" and new["status"] == "not_needed":
                    removed.append(new["name"])
                if old["status"] == "required" and new["status"] == "confirm":
                    pending.append(new["name"])
        condition_changes = []
        before_cond = {item["id"]: item for item in result_before["conditions"]}
        after_cond = {item["id"]: item for item in result_after["conditions"]}
        for cid in before_cond:
            if cid in after_cond and before_cond[cid]["status"] != after_cond[cid]["status"]:
                condition_changes.append({
                    "id": cid,
                    "label": after_cond[cid]["label"],
                    "before": before_cond[cid]["status_text"],
                    "after": after_cond[cid]["status_text"],
                })
        before_clean = self._normalise_facts(guide, before)
        after_clean = self._normalise_facts(guide, after)
        changed_facts = {
            key: {"before": before_clean.get(key), "after": after_clean.get(key)}
            for key in sorted(set(before_clean) | set(after_clean))
            if before_clean.get(key) != after_clean.get(key)
        }
        return {
            "matter": {"guide": guide, "name": result_after["matter"]["name"]},
            "changed_facts": changed_facts,
            "eligibility": {
                "before": result_before["eligibility"],
                "after": result_after["eligibility"],
            },
            "added": added,
            "removed": removed,
            "pending": pending,
            "status_changed": changed,
            "condition_changes": condition_changes,
            "materials": result_after["materials"],
        }

    # ------------------------------------------------------------------ summary
    def list_matters(self) -> List[Dict[str, Any]]:
        result = []
        for guide in sorted(self._matters):
            entity = self._matters[guide]
            materials = self._materials(guide)
            conditions = self._conditions(guide)
            result.append({
                "guide": guide,
                "id": entity["id"],
                "name": entity["label"],
                "version": entity["properties"].get("version"),
                "department": entity["properties"].get("dept_name"),
                "materials": len(materials),
                "conditions": len([c for c in conditions if c["properties"]["kind"] != "material_trigger"]),
                "triggers": len([c for c in conditions if c["properties"]["kind"] == "material_trigger"]),
            })
        return result

    def show(self, matter: str) -> Dict[str, Any]:
        guide = self._resolve_matter(matter)
        entity = self._matters[guide]
        conditions = self._conditions(guide)
        return {
            "matter": entity,
            "conditions": conditions,
            "materials": [material for _, material in self._materials(guide)],
            "facts": self.facts_for_matter(guide),
        }
