"""Search the two packaged pilot guides by section with BM25."""

from functools import lru_cache

from .chunking import finalize_chunks, struct_split
from .guides import REGION_CODE, SNAPSHOT_ID, load_pilot_guides, source_at
from .knowledge import Document, Index


@lru_cache(maxsize=24)
def _index(matter, version, sections):
    records = {}
    documents = []
    for guide in load_pilot_guides().values():
        if (matter and guide["id"] != matter) or (version and guide["version"] != version):
            continue
        chunks = struct_split({"doc_id": guide["id"], "title": guide["title"], "text": guide["text"]})
        for chunk in finalize_chunks(chunks, "struct"):
            if sections and chunk["section"] not in sections:
                continue
            start, end = chunk["line_start"], chunk["line_end"]
            records[chunk["chunk_id"]] = source_at(guide, start, end, section=chunk["section"])
            documents.append(Document(chunk["chunk_id"], "", chunk["search_text"]))
    return Index(documents), records


def retrieve_evidence(request: dict) -> dict:
    """Rank guide passages within the selected snapshot and optional matter."""
    if not isinstance(request, dict):
        return {"status": "error", "hits": [], "error": "invalid_request"}
    query = request.get("query")
    count = request.get("top_k", 3)
    matter = request.get("matter_id", "")
    version = request.get("guide_version", "")
    sections = request.get("sections", [])
    if (
        request.get("api_version") != "1" or request.get("snapshot_id") != SNAPSHOT_ID
        or request.get("region_code") != REGION_CODE or not isinstance(query, str) or not query.strip()
        or type(count) is not int or not 1 <= count <= 10 or not isinstance(matter, str)
        or not isinstance(version, str) or not isinstance(sections, list)
        or any(not isinstance(section, str) for section in sections)
    ):
        return {"status": "error", "hits": [], "error": "invalid_request"}
    index, records = _index(matter, version, tuple(sorted(set(sections))))
    hits = [
        dict(records[doc.id], chunk_id=doc.id, score=score, score_type="bm25")
        for score, doc in index.rank(query, top_k=count)
    ]
    return {"status": "ok" if hits else "no_match", "hits": hits}
