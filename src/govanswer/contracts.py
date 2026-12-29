"""Shared value types for the conversation modules."""

from dataclasses import dataclass, field
from typing import Mapping, Optional, Union


Fact = Union[bool, int, str]


@dataclass(frozen=True)
class Interpretation:
    candidates: tuple[str, ...] = ()
    goal: Optional[str] = None
    facts: Mapping[str, Optional[Fact]] = field(default_factory=dict)
    query: str = ""
    subject: Optional[str] = None
    cannot_confirm: bool = False
    matter_question: str = ""
    dialogue_act: str = ""


@dataclass(frozen=True, order=True)
class Reference:
    start: int
    end: int


@dataclass(frozen=True)
class Evidence:
    matter: str
    version: str
    url: str
    section: str
    lines: Optional[Reference]
    text: str
    title: str = ""
    region: str = ""
    source_id: str = ""
    chunk_id: str = ""
    kg_nodes: tuple[str, ...] = ()


@dataclass(frozen=True)
class Case:
    matter: str
    subject: str = "self"
    goal: str = "eligibility"
    facts: Mapping[str, Fact] = field(default_factory=dict)
    pending: Optional[str] = None
    clarification: str = ""  # dialogue progress, never sent as a fact to the graph
