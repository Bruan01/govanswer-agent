"""Build the government knowledge graph from the 12 raw guide JSON files.

Every entity and relation carries an ``evidence`` list.  Each evidence item is
``{guide, version, field, quote}`` where ``field`` is a 1-based JSON path inside
the source JSON (e.g. ``AUDIT_MATERIAL[4].ACCEPT_STAND``) and ``quote`` must be
found in that field.  ``validate_evidence`` enforces this, so a built graph can
always be audited against the source snapshots.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .rules import FACTS, RULES, SCHEMA

_TOKEN = re.compile(r"([A-Za-z0-9_]+)(?:\[(\d+)\])?\Z")


def field_value(data: Dict[str, Any], path: str) -> Any:
    """Resolve a dotted path with 1-based list indexes inside a guide object."""
    cur: Any = data
    for part in path.split("."):
        match = _TOKEN.fullmatch(part)
        if not match:
            raise ValueError(f"bad field path: {path}")
        name, index = match.group(1), match.group(2)
        if not isinstance(cur, dict) or name not in cur:
            raise ValueError(f"field not found: {path}")
        cur = cur[name]
        if index is not None:
            if not isinstance(cur, list):
                raise ValueError(f"not a list at {path}")
            i = int(index) - 1
            if i < 0 or i >= len(cur):
                raise ValueError(f"index out of range: {path}")
            cur = cur[i]
    return cur


def _quote_for(value: Any) -> str:
    if value is None:
        raise ValueError("evidence field is null")
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def collect_facts(expr: Dict[str, Any]) -> List[str]:
    """Return all fact keys referenced by a condition expression (sorted)."""
    found: set = set()

    def walk(node: Any) -> None:
        if not isinstance(node, dict):
            return
        if "fact" in node:
            found.add(node["fact"])
        for key in ("args",):
            for child in node.get(key, []) or []:
                walk(child)
        if "arg" in node:
            walk(node["arg"])

    walk(expr)
    return sorted(found)


def eval_fact(expr: Dict[str, Any], facts: Dict[str, Any]) -> Any:
    """Three-valued evaluation of a condition expression over facts.

    Returns True, False or None (unknown).
    """
    op = expr.get("op")
    if op == "and":
        values = [eval_fact(a, facts) for a in expr.get("args", [])]
        if any(v is False for v in values):
            return False
        if any(v is None for v in values):
            return None
        return True
    if op == "or":
        values = [eval_fact(a, facts) for a in expr.get("args", [])]
        if any(v is True for v in values):
            return True
        if any(v is None for v in values):
            return None
        return False
    if op == "not":
        value = eval_fact(expr["arg"], facts)
        return None if value is None else (not value)
    fact = expr.get("fact")
    if fact not in facts:
        return None
    value = facts[fact]
    if op == "eq":
        return value == expr["value"]
    if op == "in":
        return value in expr["values"]
    if op in (">=", ">", "<=", "<"):
        if value is None:
            return None
        target = expr["value"]
        return {
            ">=": value >= target,
            ">": value > target,
            "<=": value <= target,
            "<": value < target,
        }[op]
    raise ValueError(f"unknown operator: {op}")


def eval_condition_expr(expr: Dict[str, Any], statuses: Dict[str, Any]) -> Any:
    """Three-valued evaluation of an eligibility expression over conditions."""
    op = expr.get("op")
    if op == "and":
        values = [eval_condition_expr(a, statuses) for a in expr.get("args", [])]
        if any(v is False for v in values):
            return False
        if any(v is None for v in values):
            return None
        return True
    if op == "or":
        values = [eval_condition_expr(a, statuses) for a in expr.get("args", [])]
        if any(v is True for v in values):
            return True
        if any(v is None for v in values):
            return None
        return False
    if op == "not":
        value = eval_condition_expr(expr["arg"], statuses)
        return None if value is None else (not value)
    if "condition" in expr:
        return statuses.get(expr["condition"])
    raise ValueError(f"unknown eligibility expression: {expr}")


class _Builder:
    def __init__(self, guides: Dict[str, Dict[str, Any]]):
        self.guides = guides
        self.entities: List[Dict[str, Any]] = []
        self.relations: List[Dict[str, Any]] = []
        self._entity_ids: set = set()
        self._relationship_counter = 0
        self._fact_evidence: Dict[str, List[Dict[str, Any]]] = {}
        self._matters: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------------ utils
    def evidence(self, guide_id: str, field: str, quote: Optional[str] = None) -> Dict[str, Any]:
        data = self.guides[guide_id]
        value = field_value(data, field)
        if quote is None:
            quote = _quote_for(value)
        else:
            if quote not in _quote_for(value):
                raise ValueError(f"{guide_id} {field}: quote not found: {quote!r}")
        return {
            "guide": guide_id,
            "version": str(data["AUDIT_ITEM"].get("TASK_VERSION", "")),
            "field": field,
            "quote": quote,
        }

    def add_entity(self, entity: Dict[str, Any]) -> None:
        if entity["id"] in self._entity_ids:
            raise ValueError(f"duplicate entity id: {entity['id']}")
        self._entity_ids.add(entity["id"])
        self.entities.append(entity)

    def add_relation(self, rel_type: str, source: str, target: str,
                     evidence: List[Dict[str, Any]], properties: Optional[Dict[str, Any]] = None) -> None:
        for entity_id in (source, target):
            if entity_id not in self._entity_ids:
                raise ValueError(f"relation {rel_type}: unknown entity {entity_id}")
        self._relationship_counter += 1
        self.relations.append({
            "id": f"REL-{self._relationship_counter:04d}",
            "type": rel_type,
            "source": source,
            "target": target,
            "properties": properties or {},
            "evidence": evidence,
        })

    # ------------------------------------------------------------------ build
    def build(self) -> Dict[str, Any]:
        self._add_fact_entities()
        for guide_id in sorted(self.guides):
            self._build_guide(guide_id)
        self._finalize_fact_evidence()
        self._validate()
        summary = {
            "guides": len(self.guides),
            "entity_count": len(self.entities),
            "relation_count": len(self.relations),
            "by_entity_type": {},
            "by_relation_type": {},
            "per_matter": self._per_matter(),
            "source_guides": sorted(self.guides),
        }
        for entity in self.entities:
            summary["by_entity_type"][entity["type"]] = summary["by_entity_type"].get(entity["type"], 0) + 1
        for rel in self.relations:
            summary["by_relation_type"][rel["type"]] = summary["by_relation_type"].get(rel["type"], 0) + 1
        return summary

    def _build_guide(self, guide_id: str) -> None:
        data = self.guides[guide_id]
        item = data["AUDIT_ITEM"]
        version = str(item.get("TASK_VERSION", ""))
        matter_id = f"M-{guide_id}"
        # --- matter
        handle_types = [part.strip() for part in (item.get("HANDLE_TYPE_TEXT") or "").split(",") if part.strip()]
        matter_props = {
            "guide": guide_id,
            "name": item.get("TASK_NAME"),
            "version": version,
            "task_code": item.get("TASK_CODE"),
            "dept_name": item.get("DEPT_NAME"),
            "area": item.get("AREA_CODE_TEXT"),
            "handle_types": handle_types,
            "promise_days": item.get("PROMISE_DAY"),
            "url": item.get("TRANSACT_WEB_URL") or "",
            "eligibility": RULES.get(guide_id, {}).get("eligibility"),
        }
        self.add_entity({
            "id": matter_id,
            "type": "Matter",
            "label": item.get("TASK_NAME") or guide_id,
            "properties": matter_props,
            "evidence": [
                self.evidence(guide_id, "AUDIT_ITEM.TASK_NAME"),
                self.evidence(guide_id, "AUDIT_ITEM.TASK_CODE"),
                self.evidence(guide_id, "AUDIT_ITEM.TASK_VERSION"),
                self.evidence(guide_id, "AUDIT_ITEM.AREA_CODE_TEXT"),
                self.evidence(guide_id, "AUDIT_ITEM.DEPT_NAME"),
                self.evidence(guide_id, "AUDIT_ITEM.HANDLE_TYPE_TEXT"),
            ],
        })
        self._matters[guide_id] = {"matter_id": matter_id, "materials": 0, "conditions": 0, "triggers": 0}

        # --- department
        dept_code = item.get("DEPT_CODE") or item.get("TONGYI_CODE") or guide_id
        dept_id = f"DEPT-{dept_code}"
        if dept_id not in self._entity_ids:
            self.add_entity({
                "id": dept_id,
                "type": "Department",
                "label": item.get("DEPT_NAME") or str(dept_code),
                "properties": {"code": dept_code, "name": item.get("DEPT_NAME")},
                "evidence": [self.evidence(guide_id, "AUDIT_ITEM.DEPT_NAME")],
            })
        self.add_relation("HANDLED_BY", matter_id, dept_id,
                          [self.evidence(guide_id, "AUDIT_ITEM.DEPT_NAME")])

        # --- channels
        for channel in handle_types:
            channel_id = f"CH-{channel}"
            if channel_id not in self._entity_ids:
                self.add_entity({
                    "id": channel_id,
                    "type": "Channel",
                    "label": channel,
                    "properties": {"name": channel},
                    "evidence": [self.evidence(guide_id, "AUDIT_ITEM.HANDLE_TYPE_TEXT", channel)],
                })
            self.add_relation("AVAILABLE_VIA", matter_id, channel_id,
                              [self.evidence(guide_id, "AUDIT_ITEM.HANDLE_TYPE_TEXT", channel)])

        # --- materials
        rules = RULES.get(guide_id, {})
        material_ids: Dict[str, str] = {}
        for ordinal, material in enumerate(data.get("AUDIT_MATERIAL") or [], 1):
            source_material_id = f"MAT-{guide_id}-{ordinal:02d}"
            parts = [(source_material_id, material.get("MATERIAL_NAME") or "", None)]
            if guide_id == "FS-001" and ordinal == 6:
                parts = [
                    (source_material_id, "申请人银行存折或借记卡", "需提供申请人本人的银行存折、借记卡"),
                    (source_material_id + "-risk", "高风险情形下的劳动关系证明资料", "证明劳动关系存续的相关有效材料"),
                ]
            for material_id, name, quote in parts:
                material_ids[name] = material_id
                material_props = {
                    "guide": guide_id,
                    "ordinal": ordinal,
                    "source_material_id": source_material_id,
                    "name": name,
                    "need_level": material.get("IS_NEED_TEXT"),
                    "material_type": material.get("MATERIAL_TYPE_TEXT"),
                    "source_type": material.get("SOURCE_TYPE_TEXT"),
                    "accept_standard": material.get("ACCEPT_STAND"),
                    "remark": material.get("REMARK"),
                    "fill_explian": material.get("FILL_EXPLIAN"),
                    "material_id": material.get("MATERIALID"),
                    "trigger_ids": [t["id"] for t in rules.get("conditions", [])
                                    if t.get("kind") == "material_trigger" and t.get("material") == name],
                }
                if quote:
                    evidence = [self.evidence(guide_id, f"AUDIT_MATERIAL[{ordinal}].ACCEPT_STAND", quote)]
                else:
                    evidence = [self.evidence(guide_id, f"AUDIT_MATERIAL[{ordinal}].MATERIAL_NAME")]
                    for field_name in ("ACCEPT_STAND", "REMARK", "FILL_EXPLIAN"):
                        if material.get(field_name):
                            evidence.append(self.evidence(guide_id, f"AUDIT_MATERIAL[{ordinal}].{field_name}"))
                self.add_entity({
                    "id": material_id,
                    "type": "Material",
                    "label": name,
                    "properties": material_props,
                    "evidence": evidence,
                })
                self.add_relation("REQUIRES_MATERIAL", matter_id, material_id, evidence,
                                  {"need_level": material.get("IS_NEED_TEXT")})
                self._matters[guide_id]["materials"] += 1

        # --- conditions & triggers
        for condition in rules.get("conditions", []):
            cid = condition["id"]
            cid_entity = f"COND-{cid}"
            field = condition.get("field", "AUDIT_ITEM.ACCEPT_CONDITION")
            evidence = [self.evidence(guide_id, field, condition.get("quote"))]
            facts = collect_facts(condition["expr"])
            kind = condition["kind"]
            self.add_entity({
                "id": cid_entity,
                "type": "Condition",
                "label": condition["label"],
                "properties": {
                    "condition_id": cid,
                    "guide": guide_id,
                    "kind": kind,
                    "expr": condition["expr"],
                    "facts": facts,
                },
                "evidence": evidence,
            })
            if kind == "material_trigger":
                self._matters[guide_id]["triggers"] += 1
                target_name = condition["material"]
                if target_name not in material_ids:
                    raise ValueError(f"{guide_id}: trigger {cid} references unknown material {target_name!r}")
                self.add_relation("TRIGGERS_MATERIAL", cid_entity, material_ids[target_name], evidence,
                                  {"label": condition["label"]})
            else:
                self._matters[guide_id]["conditions"] += 1
                self.add_relation("REQUIRES_CONDITION", matter_id, cid_entity, evidence,
                                  {"kind": kind})

            if cid == "FS-001-C1":
                facts = [*facts, "insurance_months"]  # 输入月数时，在查询时确定是否满一年。
            for fact_key in facts:
                if fact_key not in FACTS:
                    raise ValueError(f"{cid}: unknown fact {fact_key}")
                self._fact_evidence.setdefault(fact_key, []).append(evidence[0])
                self.add_relation("USES_FACT", cid_entity, f"FACT-{fact_key}", evidence)

        # --- legal basis
        for index, law in enumerate(item.get("LAW") or [], 1):
            number = (law.get("ACCORDINGNUMBER") or "").strip()
            content = (law.get("TERMSCONTENT") or "").strip()
            excerpt = content[:300]
            base_field = f"AUDIT_ITEM.LAW[{index}].ACCORDINGNUMBER"
            if not number:
                number = "法律依据"
                base_field = f"AUDIT_ITEM.LAW[{index}].TERMSCONTENT"
                quote = excerpt
            else:
                quote = number
            law_id = f"LAW-{guide_id}-{index:02d}"
            if law_id in self._entity_ids:
                continue
            self.add_entity({
                "id": law_id,
                "type": "LegalBasis",
                "label": number,
                "properties": {
                    "guide": guide_id,
                    "number": number,
                    "order": law.get("ORDERNUMBER"),
                    "effective_date": law.get("SSRQ"),
                    "url": law.get("LAWURL") or "",
                    "content_excerpt": excerpt,
                    "content_length": len(content),
                },
                "evidence": [self.evidence(guide_id, base_field, quote)],
            })
            self.add_relation("HAS_LEGAL_BASIS", matter_id, law_id,
                              [self.evidence(guide_id, base_field, quote)])

    # --------------------------------------------------------------- facts etc
    def _add_fact_entities(self) -> None:
        for key in sorted(FACTS):
            definition = FACTS[key]
            self.add_entity({
                "id": f"FACT-{key}",
                "type": "Fact",
                "label": definition["name"],
                "properties": dict(definition, key=key),
                "evidence": [],
            })

    def _finalize_fact_evidence(self) -> None:
        for key, items in self._fact_evidence.items():
            entity = self.entities_by_id().get(f"FACT-{key}")
            if entity is None:
                continue
            seen = set()
            unique = []
            for item in items:
                marker = (item["guide"], item["field"], item["quote"])
                if marker not in seen:
                    seen.add(marker)
                    unique.append(item)
            entity["evidence"] = unique

    def entities_by_id(self) -> Dict[str, Dict[str, Any]]:
        return {entity["id"]: entity for entity in self.entities}

    # ------------------------------------------------------------- validation
    def _validate(self) -> None:
        for entity in self.entities:
            for item in entity.get("evidence", []):
                self._validate_evidence(item, f"entity {entity['id']}")
        for rel in self.relations:
            for item in rel.get("evidence", []):
                self._validate_evidence(item, f"relation {rel['id']}")
        for guide_id in sorted(self.guides):
            if guide_id not in RULES:
                raise ValueError(f"no rules for {guide_id}")

    def _validate_evidence(self, evidence: Dict[str, Any], where: str) -> None:
        guide_id = evidence["guide"]
        if guide_id not in self.guides:
            raise ValueError(f"{where}: unknown guide {guide_id}")
        value = field_value(self.guides[guide_id], evidence["field"])
        if evidence["quote"] not in _quote_for(value):
            raise ValueError(f"{where}: quote not in {guide_id} {evidence['field']}")

    def _per_matter(self) -> Dict[str, Any]:
        return {key: dict(value) for key, value in self._matters.items()}


def build_kg(source_dir: Optional[str] = None, out_dir: Optional[str] = None) -> Dict[str, Any]:
    """Build ``entities.jsonl`` / ``relations.jsonl`` / ``summary.json``.

    ``source_dir`` defaults to the bundled ``data/kg/source``; when an external
    source directory is given its JSON files are copied into ``out_dir/source``
    so later rebuilds can be reproduced offline.
    """
    package_dir = Path(__file__).resolve().parent.parent
    out = Path(out_dir) if out_dir else package_dir / "data" / "kg"
    src = Path(source_dir) if source_dir else out / "source"
    if source_dir is None and not src.is_dir():
        src = package_dir / "data" / "kg" / "source"
    if not src.is_dir():
        raise FileNotFoundError(
            f"source directory not found: {src}; pass --source pointing at the 12 guide JSON files"
        )
    out.mkdir(parents=True, exist_ok=True)
    copied = out / "source"
    if src.resolve() != copied.resolve():
        copied.mkdir(parents=True, exist_ok=True)
        for path in sorted(src.glob("*.json")):
            shutil.copy2(path, copied / path.name)
    guides: Dict[str, Dict[str, Any]] = {}
    for path in sorted(copied.glob("*.json")):
        if path.name.startswith("FS-"):
            guides[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    if len(guides) != 12:
        raise ValueError(f"expected 12 FS-*.json guides, found {len(guides)}: {sorted(guides)}")

    builder = _Builder(guides)
    summary = builder.build()
    with (out / "entities.jsonl").open("w", encoding="utf-8") as handle:
        for entity in builder.entities:
            handle.write(json.dumps(entity, ensure_ascii=False) + "\n")
    with (out / "relations.jsonl").open("w", encoding="utf-8") as handle:
        for rel in builder.relations:
            handle.write(json.dumps(rel, ensure_ascii=False) + "\n")
    (out / "schema.json").write_text(json.dumps(SCHEMA, ensure_ascii=False, indent=2), encoding="utf-8")
    summary["source_dir"] = "source"
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
