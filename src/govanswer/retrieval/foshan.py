"""Index locally collected Foshan reference material without publishing the corpus."""

from collections import defaultdict
from dataclasses import replace
import json
from pathlib import Path
import re
from urllib.parse import urlparse

from ..contracts import Evidence
from .passages import passages
from .knowledge import Document, Index, tokenize


DISTRICTS = {
    "440604": "禅城", "440605": "南海", "440606": "顺德",
    "440607": "三水", "440608": "高明",
}
CITY = "440600"
EXPORT_FILES = ("guides.jsonl", "materials.jsonl", "articles.jsonl", "faqs.jsonl")
SECTIONS = {"guide": "办事指南", "material": "申请材料", "article": "知识条目", "faq": "官方问答"}


def region_codes(text: str) -> tuple[str, ...]:
    districts = tuple(code for code, name in DISTRICTS.items() if name in text)
    return districts or ((CITY,) if any(word in text for word in ("市本级", "市级", "市直")) else ())


def district_name(code: str) -> str:
    if code == CITY:
        return "佛山市本级"
    district = DISTRICTS.get(code)
    return f"{district}区" if district else ""


def stated_region(text: str) -> str:
    text = text.strip().rstrip("。！!").strip()
    place = r"(?:佛山市?)?(?:禅城|南海|顺德|三水|高明)(?:区)?|佛山市本级|市本级|市直"
    if not re.fullmatch(rf"(?:(?:我(?:现在)?在|我住在|在|查|想查|改查|换成)\s*)?(?:{place})", text):
        return ""
    codes = region_codes(text)
    return codes[0] if len(codes) == 1 else ""


def _rows(directory):
    for name in EXPORT_FILES:
        path = directory / name
        if path.is_file():
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    if line.strip():
                        yield json.loads(line)


class FoshanCorpus:
    """Support both global discovery and scoped reference lookups."""

    def __init__(self, directory):
        groups = defaultdict(list)
        self.evidence = {}
        self.record_count = 0
        self.chunk_topics = {}
        self.titles = {}
        documents = []
        for row in _rows(Path(directory)):
            if row.get("usage") != "reference" or row.get("kind") not in SECTIONS:
                continue
            topics = row.get("topic_ids") or []
            region = row.get("region_code")
            url = urlparse(row.get("url", ""))
            if not topics or region not in (CITY, *DISTRICTS) or url.scheme != "https" or not url.netloc:
                continue

            chunks = list(passages(row))
            if not chunks:
                continue
            self.record_count += 1
            for number, (label, lines, body) in enumerate(chunks, 1):
                chunk_id = f'{row["id"]}:{number}'
                section = SECTIONS[row["kind"]] + (" · " + label if label else "")
                version = str(row.get("version") or "")
                self.evidence[chunk_id] = Evidence(
                    "", version, row["url"], section, lines, body,
                    title=row["title"], region=row["region"], source_id=row["id"], chunk_id=chunk_id,
                )
                doc = Document(chunk_id, row["title"], label + " " + body, region)
                documents.append(doc)
                self.chunk_topics[chunk_id] = topics
                for topic in topics:
                    groups[topic, region].append(doc)
                    self.titles.setdefault(topic, row.get("parent_title") or row["title"])
        self.global_index = Index(documents)
        self.indexes = {key: Index(documents) for key, documents in groups.items()}
        self.topics = frozenset(topic for topic, _ in self.indexes)

    def discover(self, query, region=""):
        query = discovery_query(query)
        docs = self.global_index.search(query, region, top_k=100)
        return diverse_hits(query, ((self.evidence[d.id], self.chunk_topics[d.id]) for d in docs))

    def catalog(self, region):
        return {t: self.titles[t] for t in self.topics_for_region(region)}

    def topics_for_region(self, region: str) -> frozenset[str]:
        return frozenset(topic for topic, district in self.indexes if district == region) if region else self.topics

    def covers(self, matter: str) -> bool:
        return matter in self.topics

    def search(self, matter: str, query: str, region: str) -> tuple[Evidence, ...]:
        index = self.indexes.get((matter, region))
        if index is None:
            return ()
        candidates = index.search(expand_query(scoped_query(query, region)), top_k=12)
        return select_hits(matter, [self.evidence[doc.id] for doc in candidates])


def scoped_query(query, region):
    """Drop the already selected location prefix, preserving other places in the question."""
    place = DISTRICTS.get(region)
    if place:
        prefix = rf"(?:佛山市?)?{place}区?"
    elif region == CITY:
        prefix = r"(?:佛山市?)?(?:市本级|市级|市直|本级)"
    else:
        return query.strip()
    return re.sub(rf"^(?:我在|在)?{prefix}[，,、：: ]*", "", query.strip()).strip()


def expand_query(query):
    loss_terms = " 遗失 挂失 补领" if re.search(r"丢了|丢失|弄丢|不见", query) else ""
    query = re.sub(r"怎么办|怎么|如何|请问|我想问|需要|什么|可以|请教", " ", query)
    return query.replace("社保卡", "社会保障卡 社保卡") + loss_terms


def select_hits(matter, candidates):
    hits = {}
    seen_ids = set()
    if matter == "FS-007":
        # Multi-topic guides share a title across chunks for first issue,
        # exchange and reissue. Require reissue evidence in the body itself.
        candidates = [doc for doc in candidates if re.search(r"补发|补办|遗失|被盗", doc.text)]
        candidates.sort(key=lambda doc: "遗失补发" not in doc.text)
    for source in candidates:
        # Repeated FAQ entries and multiple chunks from one record should
        # not crowd out other evidence in the short chat response.
        key = (source.title, source.text)
        if source.source_id in seen_ids or key in hits:
            continue
        if source.source_id:
            seen_ids.add(source.source_id)
        hits[key] = replace(source, matter=matter)
        if len(hits) == 3:
            break
    return tuple(hits.values())


def load_foshan_corpus(export=None):
    if export is not None:
        path = Path(export)
        if not any((path / name).is_file() for name in EXPORT_FILES):
            raise ValueError(f"未找到佛山采集导出文件：{path}")
        return FoshanCorpus(path)
    local = Path("var/foshan/export")
    if any((local / name).is_file() for name in EXPORT_FILES):
        return FoshanCorpus(local)
    # Source checkouts can provide the published material index. Installed
    # wheels only use it when explicitly supplied alongside the application.
    snapshot = Path("data/foshan/stage1/20261228")
    if (snapshot / "materials.jsonl").is_file():
        return FoshanCorpus(snapshot)
    return None


def discovery_query(query):
    # Location and generic request words alone should never establish a match.
    query = re.sub(r"佛山市?|(?:禅城|南海|顺德|三水|高明)区?|市本级|办理|申请|哪些|资料|材料|多久|条件|能否|咨询", " ", query)
    query = re.sub(r"手续|要办|现在|最近|公司|今年|工作了|请问|想查|我想|怎么|可以|什么", " ", query)
    return " ".join(t for t in tokenize(expand_query(query)) if len(t) > 1 and not t.isdigit())


def diverse_hits(query, rows):
    """Prefer distinct topics over many copies of the same guide."""
    terms = set(tokenize(query))
    if not terms:
        return ()
    topics, seen = {}, set()
    for hit, labels in rows:
        if hit.source_id in seen or not labels:
            continue
        title = set(tokenize(hit.title))
        # A passing mention in another service's body or required documents
        # is not evidence that we have a guide for the requested service.
        shared = terms & title
        distinctive = shared - {"遗失", "补领", "挂失", "丢了", "保险", "申领", "支付", "领取", "登记"}
        if hit.section.startswith("申请材料") or not distinctive:
            continue
        if len(terms) > 1 and len(shared) < 2 and not distinctive & {"失业", "补贴", "生育"}:
            continue
        # Shared documents do not uniquely identify a service.
        label = labels[0] if len(labels) == 1 else ""
        if label == "FS-007" and not select_hits(label, [hit]):
            continue
        bucket = topics.setdefault(label or hit.title, [])
        if len(bucket) < 2:
            bucket.append(replace(hit, matter=label))
            seen.add(hit.source_id)
    return tuple(group[i] for i in range(2) for group in topics.values() if len(group) > i)[:6]
