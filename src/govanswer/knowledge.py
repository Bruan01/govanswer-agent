"""Compatibility entry points for the original knowledge index."""

from .retrieval.knowledge import Document, Index, load_documents, tokenize


__all__ = ["Document", "Index", "load_documents", "tokenize"]
