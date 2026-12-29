"""Versioned source lookup for the bundled pilot guides."""

from functools import lru_cache
from importlib.resources import files
import json

from ..contracts import Evidence, Reference


SNAPSHOT_ID = "foshan-week1-20261221"
REGION_CODE = "440607"
PILOT_VERSIONS = {"FS-001": "50", "FS-002": "13"}


@lru_cache(maxsize=1)
def load_pilot_guides():
    path = files("govanswer").joinpath("data").joinpath("pilot.jsonl")
    return {row["id"]: row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())}


def source_at(guide, start, end, *, section=None):
    lines = guide["text"].splitlines()
    if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
        return None
    text = "\n".join(lines[start - 1:end])
    if not text.strip():
        return None
    if section is None:
        section = next((line[3:] for line in reversed(lines[:start]) if line.startswith("## ")), "")
    matter, version = guide["id"], str(guide["version"])
    return {
        "source_id": f"{matter}@{version}:L{start}-L{end}",
        "matter_id": matter, "guide_version": version, "region_code": REGION_CODE,
        "section": section, "line_start": start, "line_end": end,
        "text": text, "url": guide["url"],
    }


def fetch_evidence(request: dict) -> dict:
    """Return the exact cited passages and report each unavailable source."""
    if (not isinstance(request, dict) or request.get("api_version") != "1"
            or request.get("snapshot_id") != SNAPSHOT_ID or not isinstance(request.get("sources"), list)):
        return {"status": "error", "evidence": [], "missing_sources": [], "error": "invalid_request"}

    guides = load_pilot_guides()
    evidence, missing = [], []
    for locator in request["sources"]:
        if not isinstance(locator, dict) or not isinstance(locator.get("matter_id"), str):
            missing.append({"source": locator, "reason": "invalid_source"})
            continue
        guide = guides.get(locator["matter_id"])
        if guide is None or str(guide["version"]) != locator.get("guide_version"):
            missing.append({"source": locator, "reason": "guide_version_not_found"})
            continue
        source = source_at(guide, locator.get("line_start"), locator.get("line_end"))
        if (source is None or locator.get("source_id", source["source_id"]) != source["source_id"]
                or locator.get("region_code", REGION_CODE) != REGION_CODE):
            missing.append({"source": locator, "reason": "invalid_source"})
            continue
        evidence.append(source)
    status = ("partial" if missing else "ok") if evidence else "no_match"
    return {"status": status, "evidence": evidence, "missing_sources": missing}


class PilotEvidence:
    """Adapt exact evidence lookup to the conversational workflow."""

    def __call__(
        self, matter: str, version: str, query: str, references: tuple[Reference, ...],
    ) -> tuple[Evidence, ...]:
        result = fetch_evidence({
            "api_version": "1", "snapshot_id": SNAPSHOT_ID,
            "sources": [{"matter_id": matter, "guide_version": version,
                         "line_start": ref.start, "line_end": ref.end} for ref in references],
        })
        return tuple(
            Evidence(matter, version, item["url"], item["section"],
                     Reference(item["line_start"], item["line_end"]), item["text"],
                     title=load_pilot_guides()[matter]["title"], region=load_pilot_guides()[matter]["region"],
                     source_id=item["source_id"])
            for item in result["evidence"]
        )
