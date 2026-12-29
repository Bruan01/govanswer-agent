"""Load and rank source records using a small Chinese-aware BM25 index."""

from collections import Counter
from dataclasses import dataclass
from importlib.resources import files
import json
import math
from pathlib import Path
import re
from typing import Optional
from urllib.parse import urlparse


@dataclass(frozen=True)
class Document:
    id: str
    title: str
    text: str
    region: str = ""
    url: str = ""
    updated: str = ""
    demo: bool = False

    def source(self) -> dict:
        return {
            "id": self.id, "title": self.title, "region": self.region,
            "url": self.url, "updated": self.updated, "demo": self.demo,
        }


def load_documents(path: Optional[str] = None) -> list[Document]:
    raw = (Path(path).read_text(encoding="utf-8") if path else
           files("govanswer").joinpath("data/demo.jsonl").read_text(encoding="utf-8"))
    documents = []
    seen = set()
    for number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            if not isinstance(record, dict):
                raise ValueError("record must be an object")
            for field in ("id", "title", "text"):
                if not isinstance(record.get(field), str) or not record[field].strip():
                    raise ValueError(f"{field} must be a nonempty string")
            for field in ("region", "url", "updated"):
                if not isinstance(record.get(field, ""), str):
                    raise ValueError(f"{field} must be a string")
            if not isinstance(record.get("demo", False), bool):
                raise ValueError("demo must be a boolean")
            doc = Document(**{key: record[key] for key in Document.__dataclass_fields__ if key in record})
            if not re.fullmatch(r"[A-Za-z0-9_-]+", doc.id) or doc.id in seen:
                raise ValueError("id must be unique and contain only letters, digits, _ or -")
            if len(doc.text) > 12000:
                raise ValueError("text exceeds 12000 characters; split it into smaller records")
            if doc.url and (urlparse(doc.url).scheme != "https" or not urlparse(doc.url).netloc):
                raise ValueError("url must be an absolute HTTPS URL")
            seen.add(doc.id)
            documents.append(doc)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"knowledge line {number}: {exc}") from exc
    if not documents:
        raise ValueError("knowledge base is empty")
    return documents


def tokenize(value: str) -> list[str]:
    tokens = []
    for part in re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", value.lower()):
        if "\u4e00" <= part[0] <= "\u9fff" and len(part) > 1:
            tokens.extend(part[i:i + 2] for i in range(len(part) - 1))
        else:
            tokens.append(part)
    return tokens


class Index:
    def __init__(self, documents: list[Document]):
        self.documents = documents
        self.counts = [Counter(tokenize(d.title + " " + d.title + " " + d.text))
                       for d in documents]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = sum(self.lengths) / max(1, len(self.lengths)) or 1
        self.df = Counter(token for counts in self.counts for token in counts)

    def search(self, question: str, region: str = "", top_k: int = 3) -> list[Document]:
        return [doc for _, doc in self.rank(question, region, top_k)]

    def weight(self, term: str, frequency: int, length: int) -> float:
        idf = math.log(1 + (len(self.documents) - self.df[term] + 0.5) / (self.df[term] + 0.5))
        return idf * frequency * 2.2 / (frequency + 1.2 * (0.25 + 0.75 * length / self.average))

    def rank(self, question: str, region: str = "", top_k: int = 3) -> list[tuple[float, Document]]:
        query = set(tokenize(question))
        ranked = []
        for doc, counts, length in zip(self.documents, self.counts, self.lengths):
            if region and doc.region not in (region, "全国"):
                continue
            score = 0.0
            for term in query:
                frequency = counts.get(term, 0)
                if not frequency:
                    continue
                score += self.weight(term, frequency, length)
            if score > 0:
                ranked.append((score, doc.id, doc))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        return [(score, doc) for score, _, doc in ranked[:top_k]]
