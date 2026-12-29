"""Small, paged projections of the same graph used by evaluate_case."""

from collections import Counter, defaultdict
from functools import lru_cache

from .contract import _graph


TYPES = {"Matter": "事项", "Condition": "条件", "Material": "材料", "Fact": "事实",
         "Department": "办理部门", "Channel": "渠道", "LegalBasis": "法律依据"}
RELATIONS = {"HANDLED_BY": "办理部门", "AVAILABLE_VIA": "办理渠道", "REQUIRES_MATERIAL": "所需材料",
             "REQUIRES_CONDITION": "受理条件", "USES_FACT": "判断依据", "TRIGGERS_MATERIAL": "触发材料",
             "HAS_LEGAL_BASIS": "法律依据"}


class Explorer:
    def __init__(self, graph):
        self.entities = graph.entities
        self.edges = defaultdict(list)
        for edge in graph.relations:
            self.edges[edge["source"]].append(edge)
            self.edges[edge["target"]].append(edge)
        self.nodes = sorted(self.entities.values(), key=lambda n: (list(TYPES).index(n["type"]), n["id"]))
        self.stats = {"nodes": len(self.nodes), "edges": len(graph.relations), "types": TYPES,
                      "counts": Counter(n["type"] for n in self.nodes), "relations": RELATIONS}

    def brief(self, key):
        node = self.entities[key]
        return {"id": key, "label": node["label"], "type": node["type"], "degree": len(self.edges.get(key, []))}

    def page(self, kind, query, page, limit):
        q = query.casefold()
        rows = [n for n in self.nodes if (not kind or n["type"] == kind)
                and (not q or q in n["label"].casefold() or q in n["id"].casefold())]
        return {"stats": self.stats, "total": len(rows), "items": [
            self.brief(n["id"]) for n in rows[(page-1)*limit:page*limit]]}

    def neighbors(self, key, relation, page, limit, evidence_page):
        if key not in self.entities:
            return None
        node = self.entities[key]
        evidence = node.get("evidence", [])
        links = self.edges.get(key, [])
        counts = Counter(e["type"] for e in links)
        if relation:
            links = [e for e in links if e["type"] == relation]
        items = []
        for edge in links[(page-1)*limit:page*limit]:
            outgoing = edge["source"] == key
            other = edge["target"] if outgoing else edge["source"]
            items.append({"id": edge["id"], "relation": edge["type"], "outgoing": outgoing,
                          "node": self.brief(other), "properties": edge["properties"]})
        return {"node": self.brief(key), "properties": node["properties"], "counts": counts,
                "total": len(links), "items": items, "evidenceCount": len(evidence),
                "evidence": evidence[evidence_page-1:evidence_page]}


@lru_cache(maxsize=1)
def explorer():
    return Explorer(_graph())
