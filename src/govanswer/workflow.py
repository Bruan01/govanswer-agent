"""One turn of the stateful government-service workflow."""

from dataclasses import dataclass, field, replace
from typing import Callable, Mapping, Optional, Union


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
    lines: Reference
    text: str


@dataclass(frozen=True)
class Statement:
    text: str
    references: tuple[Reference, ...]


@dataclass(frozen=True)
class Question:
    field: str
    text: str
    references: tuple[Reference, ...]


@dataclass(frozen=True)
class Assessment:
    statements: tuple[Statement, ...] = ()
    question: Optional[Question] = None
    unresolved: str = ""
    eligible: Optional[bool] = None


@dataclass(frozen=True)
class Case:
    matter: str
    subject: str = "self"
    goal: str = "eligibility"
    facts: Mapping[str, Fact] = field(default_factory=dict)
    pending: Optional[str] = None


@dataclass(frozen=True)
class Session:
    cases: Mapping[tuple[str, str], Case] = field(default_factory=dict)
    active: Optional[tuple[str, str]] = None
    ambiguous_text: str = ""
    ambiguous_candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class Turn:
    state: Session
    action: str
    reply: str
    evidence: tuple[Evidence, ...] = ()

    @property
    def case(self) -> Optional[Case]:
        return self.state.cases.get(self.state.active) if self.state.active else None


class Workflow:
    def __init__(
        self,
        supported: Mapping[str, str],
        interpret_turn: Callable[[str, Optional[Case]], Interpretation],
        evaluate_case: Callable[[Case], Assessment],
        retrieve_evidence: Callable[[str, str, str, tuple[Reference, ...]], tuple[Evidence, ...]],
    ):
        self.supported = dict(supported)
        self.interpret_turn = interpret_turn
        self.evaluate_case = evaluate_case
        self.retrieve_evidence = retrieve_evidence

    def handle_turn(self, state: Session, text: str) -> Turn:
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError("message must contain 1 to 1000 characters")
        active = state.cases.get(state.active) if state.active else None
        parsed = self.interpret_turn(text, active)
        candidates = parsed.candidates
        if len(candidates) > 1:
            return Turn(
                replace(state, ambiguous_text=text, ambiguous_candidates=candidates),
                "clarify_matter", parsed.matter_question or "请确认您要咨询的办理事项。",
            )

        matter = candidates[0] if candidates else (active.matter if active else None)
        if not candidates and state.ambiguous_text:
            return Turn(state, "clarify_matter", "请先确认您要咨询的办理事项。")
        if matter is None:
            return Turn(state, "clarify_matter", "请问您要咨询失业保险金，还是孩子的出生医学证明？")
        if matter not in self.supported:
            return Turn(
                Session(cases=state.cases), "unsupported",
                "当前的规则和指南未覆盖您所问的事项。请核对该事项的办事指南。",
            )

        subject = parsed.subject
        if subject is None:
            if active and active.matter == matter:
                subject = active.subject
            else:
                subject = next((key[1] for key in reversed(state.cases) if key[0] == matter), "self")
        key = (matter, subject)
        case = state.cases.get(key, Case(matter, subject))
        prior = None
        if state.ambiguous_text and matter in state.ambiguous_candidates:
            prior = self.interpret_turn(state.ambiguous_text, case)
        facts = dict(case.facts)
        updates = dict(prior.facts) if prior else {}
        updates.update(parsed.facts)
        for name, value in updates.items():
            if value is None:
                facts.pop(name, None)
            else:
                facts[name] = value
        updated = replace(case, facts=facts, goal=parsed.goal or (prior.goal if prior else None) or case.goal)
        assessment = self.evaluate_case(updated)
        question = assessment.question
        pending = question.field if question else None
        cases = dict(state.cases)
        cases[key] = replace(updated, pending=pending)
        next_state = Session(cases, key)

        references = {ref for statement in assessment.statements for ref in statement.references}
        if question:
            references.update(question.references)
        version = self.supported[matter]
        evidence = self.retrieve_evidence(matter, version, parsed.query or text, tuple(sorted(references)))
        sourced = {
            item.lines: item for item in evidence
            if item.matter == matter and item.version == version and item.url and item.text.strip()
        }
        reply = [
            statement.text for statement in assessment.statements
            if statement.references and all(ref in sourced for ref in statement.references)
        ]
        if len(reply) < len(assessment.statements):
            reply.append("部分结论缺少对应版本的指南原文，需核对后确认。")
        if assessment.unresolved:
            reply.append(assessment.unresolved)

        if question and not (parsed.cannot_confirm and case.pending == question.field):
            reply.append(question.text)
            return Turn(next_state, "clarify", "\n".join(reply), tuple(sourced.values()))
        if question:
            reply.append("这项信息仍需确认。您核实后可以补充，我会接着判断。")
        unresolved = question or assessment.unresolved or len(sourced) < len(references)
        return Turn(
            next_state, "partial" if unresolved else "answer",
            "\n".join(reply) or "当前没有足够依据确定答复。", tuple(sourced.values()),
        )
