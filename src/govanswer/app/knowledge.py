"""Read-only admin projections. Call only after authenticating the administrator."""

from urllib.parse import parse_qs

from ..interpretation.dialogue import TITLES
from ..kg.explorer import RELATIONS, TYPES, explorer
from ..retrieval.foshan import CITY, DISTRICTS, SECTIONS, district_name
from ..retrieval.postgres import PostgresCorpus
from .application import RequestError


def knowledge_view(path, query, corpus):
    params = parse_qs(query, max_num_fields=12)

    def field(name, allowed=None, length=100):
        value = params.get(name, [""])[0].strip()
        if len(value) > length or "\0" in value or (value and allowed and value not in allowed):
            raise ValueError("查询条件无效。")
        return value

    def number(name, default, maximum=100000):
        raw = field(name, length=6) or str(default)
        if not raw.isascii() or not raw.isdecimal() or not 1 <= int(raw) <= maximum:
            raise ValueError("页码或每页数量无效。")
        return int(raw)

    page = number("page", 1)
    if path == "kg":
        return explorer().page(field("kind", TYPES), field("q"), page, number("limit", 10, 50))
    if path == "kg/node":
        result = explorer().neighbors(field("id", length=256), field("relation", RELATIONS),
                                      page, number("limit", 6, 12), number("evidence", 1))
        if result and isinstance(corpus, PostgresCorpus):
            result["links"] = corpus.links(node=result["node"]["id"], ordinal=number("evidence", 1))
    elif path in ("rag", "rag/stats", "rag/source", "rag/search"):
        if not isinstance(corpus, PostgresCorpus):
            raise RequestError(503, "当前使用本地文件。请配置 PostgreSQL，运行 govanswer rag-import 并重启服务。")
        if path == "rag/stats":
            return {**corpus.stats(), "regions": {c: district_name(c) for c in (CITY, *DISTRICTS)},
                    "topics": TITLES, "labels": SECTIONS}
        if path == "rag/search":
            topic, region, text = field("topic", TITLES), field("region", (CITY, *DISTRICTS)), field("q")
            if not (topic and region and text):
                raise ValueError("请填写检索问题并指定地区和事项。")
            mode = field("mode", ("auto", "bm25", "vector", "hybrid")) or "auto"
            hits, ranks = corpus.ranked_search(topic, text, region, mode=mode)
            return {"items": [dict(id=h.source_id, title=h.title, section=h.section,
                                   page=int(h.chunk_id.rsplit(":", 1)[1]), ranks=ranks[h.chunk_id],
                                   preview=h.text[:110]) for h in hits]}
        if path == "rag":
            return corpus.page(after=field("after", length=256), q=field("q"), kind=field("kind", SECTIONS),
                               region=field("region", (CITY, *DISTRICTS)), topic=field("topic", TITLES),
                               status=field("status", ("reference", "event_specific", "hold", "metadata")),
                               limit=number("limit", 20, 50))
        result = corpus.detail(field("id", length=256), page, number("body", 1))
        if result:
            result["links"] = corpus.links(passage=result["passage"])
            for link in result["links"]:
                link["node"] = explorer().brief(link["node_id"])
    else:
        raise RequestError(404, "不存在的知识库视图。")
    if result is None:
        raise RequestError(404, "未找到对应数据。")
    return result
