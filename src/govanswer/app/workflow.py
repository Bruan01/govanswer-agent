"""One turn of the stateful government-service workflow."""

from dataclasses import dataclass, field, replace
from typing import Callable, Mapping, Optional

from ..contracts import Case, Evidence, Interpretation, Reference
from ..interpretation.dialogue import job_loss_followup
from ..interpretation.interpreter import MATTER_TITLES
from ..retrieval.foshan import district_name
from ..retrieval.guides import REGION_CODE


@dataclass(frozen=True)
class Statement:
    text: str
    references: tuple[Reference, ...]
    node_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Question:
    field: str
    text: str
    references: tuple[Reference, ...]
    node_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Assessment:
    statements: tuple[Statement, ...] = ()
    question: Optional[Question] = None
    unresolved: str = ""
    eligible: Optional[bool] = None
    unresolved_references: tuple[Reference, ...] = ()

    @property
    def references(self) -> set[Reference]:
        refs = {ref for statement in self.statements for ref in statement.references}
        if self.question:
            refs.update(self.question.references)
        refs.update(self.unresolved_references)
        return refs


@dataclass(frozen=True)
class Session:
    cases: Mapping[tuple[str, str], Case] = field(default_factory=dict)
    active: Optional[tuple[str, str]] = None
    ambiguous_text: str = ""
    ambiguous_candidates: tuple[str, ...] = ()
    lookup_matter: str = ""
    lookup_text: str = ""
    lookup_region: str = ""
    preferred_region: str = ""
    discovery: bool = False
    needs: tuple[str, ...] = ()
    discovery_goal: str = ""
    pending_condition: str = ""
    responses: tuple[tuple[str, str], ...] = ()
    focus: str = ""
    statements: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Decision:
    """An observable business decision, independent of any model reasoning."""

    reason: str
    explanation: str
    missing_fields: tuple[str, ...] = ()
    missing_references: tuple[Reference, ...] = ()
    knowledge_gap: str = ""


@dataclass(frozen=True)
class Turn:
    state: Session
    action: str
    reply: str
    evidence: tuple[Evidence, ...] = ()
    decision: Optional[Decision] = None

    @property
    def case(self) -> Optional[Case]:
        return self.state.cases.get(self.state.active) if self.state.active else None


ASK_MATTER = "您想办理什么事项？说说遇到的情况也可以。"


def social_reply(state: Session, act: str) -> Turn:
    if act == "identity":
        reply = "我是 GovAnswer，佛山政务咨询助手。我可以帮您查办事指南、材料和办理方式。"
        return Turn(state, "answer", reply, decision=Decision("identity", "说明助手身份。"))
    if act == "thanks":
        reply = "不客气，有其他办事问题也可以继续问我。"
    elif state.active or state.ambiguous_candidates or state.lookup_matter:
        reply = "您好，可以继续补充刚才的情况，也可以告诉我想办理的新事项。"
    else:
        reply = "您好！我可以帮您查佛山的办事资料。您想办理什么事项？"
    return Turn(state, "answer", reply, decision=Decision("social", "回应问候或致谢。"))


def update_case(case, parsed, prior, text):
    facts = dict(case.facts)
    updates = dict(prior.facts) if prior else {}
    updates.update(parsed.facts)
    for name, value in updates.items():
        if value is None:
            facts.pop(name, None)
        else:
            facts[name] = value
    return replace(case, facts=facts, goal=parsed.goal or (prior.goal if prior else None) or case.goal,
                   clarification=job_loss_followup(case, parsed, text))


def pending_case(case, pending):
    return replace(case, pending=pending, clarification=case.clarification if case.pending == pending else "")


class Workflow:
    def __init__(
        self,
        supported: Mapping[str, str],
        interpret_turn: Callable[[str, Optional[Case]], Interpretation],
        evaluate_case: Callable[[Case], Assessment],
        retrieve_evidence: Callable[[str, str, str, tuple[Reference, ...]], tuple[Evidence, ...]],
        *,
        interpret_pending: Optional[Callable[[str, tuple[str, ...]], Interpretation]] = None,
    ):
        self.supported = dict(supported)
        self.interpret_turn = interpret_turn
        self.evaluate_case = evaluate_case
        self.retrieve_evidence = retrieve_evidence
        self.interpret_pending = interpret_pending

    def evidence_for(self, case, query, assessment, corpus=None):
        hits = self.retrieve_evidence(case.matter, self.supported[case.matter], query,
                                      tuple(sorted(assessment.references)))
        if hits and hasattr(corpus, "annotate"):
            claims = list(assessment.statements)
            if assessment.question:
                claims.append(assessment.question)
            nodes = {}
            for claim in claims:
                for ref in claim.references:
                    nodes.setdefault(ref, set()).update(claim.node_ids)
            return corpus.annotate(hits, nodes)
        return hits

    def describe_capabilities(self, state: Session, reference_topics=(), *, region="", summarize=False, catalog=None) -> Turn:
        titles = {**(catalog or {}), **MATTER_TITLES, "FS-002": "出生医学证明首次签发"}
        rule_matters = self.supported if region in ("", REGION_CODE) else {}
        reference_matters = [matter for matter in sorted(reference_topics) if matter in titles and matter not in rule_matters]
        district = district_name(region)
        decision = Decision("capabilities", "说明当前可查询的事项范围。")
        matters = sorted(set(rule_matters) | set(reference_matters))
        if summarize and matters:
            examples = "、".join(titles.get(matter, matter) for matter in matters[:3])
            area = district or "佛山"
            reply = f"当前可以查{area}的 {len(matters)} 类事项，例如{examples}。您想了解哪一项？"
            return Turn(state, "answer", reply, decision=decision)
        lines = []
        if rule_matters:
            names = "、".join(titles.get(matter, matter) for matter in sorted(rule_matters))
            lines.append(f"在三水区，我可以逐步帮您核对{names}的办理条件和材料。")
        if reference_matters:
            names = "；".join(titles[matter] for matter in reference_matters)
            area = district or "佛山"
            lines.append(f"我可以查{area}这些办事资料：{names}。")
        elif district and not rule_matters:
            lines.append(f"我已记住您想查{district}。目前索引里还没有这个地区的可用资料。")
        if district and (rule_matters or reference_matters):
            lines.append(f"这段对话已记下{district}，直接告诉我想办什么就行。")
        elif not district:
            lines.append("您可以先说想办什么，也可以先告诉我办理地区。")
        return Turn(state, "answer", "\n\n".join(lines), decision=decision)

    def interpret_current(self, text: str, state: Session) -> Interpretation:
        if state.ambiguous_candidates and self.interpret_pending is not None:
            return self.interpret_pending(text, state.ambiguous_candidates)
        active = state.cases.get(state.active) if state.active else None
        return self.interpret_turn(text, active)

    def handle_turn(self, state: Session, text: str, *, corpus=None) -> Turn:
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError("message must contain 1 to 1000 characters")
        active = state.cases.get(state.active) if state.active else None
        parsed = self.interpret_current(text, state)
        if parsed.dialogue_act in {"capabilities", "coverage_followup"}:
            return self.describe_capabilities(state, summarize=parsed.dialogue_act == "coverage_followup")
        if parsed.dialogue_act:
            return social_reply(state, parsed.dialogue_act)
        candidates = parsed.candidates
        if len(candidates) > 1:
            return Turn(
                replace(state, ambiguous_text=text, ambiguous_candidates=candidates),
                "clarify_matter", parsed.matter_question or "请确认您要咨询的办理事项。",
                decision=Decision("matter_unclear", "存在多个候选事项，先区分事项再判断办理条件。"),
            )

        matter = candidates[0] if candidates else (active.matter if active else None)
        if not candidates and state.ambiguous_text:
            return Turn(
                state, "clarify_matter", "请先确认您要咨询的办理事项。",
                decision=Decision("matter_unclear", "上一轮的事项歧义仍未解决。"),
            )
        if matter is None:
            return Turn(
                state, "clarify_matter", ASK_MATTER,
                decision=Decision("matter_unclear", "尚未确定事项，先确认用户的办理目标。"),
            )
        if matter not in self.supported:
            return Turn(
                Session(cases=state.cases, preferred_region=state.preferred_region), "unsupported",
                "当前的规则和指南未覆盖您所问的事项。请核对该事项的办事指南。",
                decision=Decision("unsupported", "当前事项超出已接入指南与规则的覆盖范围。"),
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
        updated = update_case(case, parsed, prior, text)
        assessment = self.evaluate_case(updated)
        question = assessment.question

        references = assessment.references
        version = self.supported[matter]
        evidence = self.evidence_for(updated, parsed.query or text, assessment, corpus)
        sourced = {
            item.lines: item for item in evidence
            if item.matter == matter and item.version == version and item.url and item.text.strip()
            and item.lines in references
        }
        missing_references = tuple(sorted(references - sourced.keys()))
        question_supported = bool(
            question and question.references and all(ref in sourced for ref in question.references)
        )
        pending = question.field if question_supported and not missing_references else None
        cases = dict(state.cases)
        cases[key] = pending_case(updated, pending)
        next_state = Session(cases, key, preferred_region=state.preferred_region)
        reply = [
            statement.text for statement in assessment.statements
            if statement.references and all(ref in sourced for ref in statement.references)
        ]
        unsupported_statements = len(reply) < len(assessment.statements)
        if unsupported_statements:
            reply.append("部分结论缺少对应版本的指南原文，需核对后确认。")
        unresolved = assessment.unresolved if all(ref in sourced for ref in assessment.unresolved_references) else ""
        if unresolved:
            reply.append(unresolved)

        missing_fields = (question.field,) if question else ()
        user_unknown = bool(question and (parsed.cannot_confirm or updated.clarification == "defer")
                            and case.pending == question.field)
        if question_supported and not user_unknown and not missing_references and not unsupported_statements:
            reply.append(question.text)
            return Turn(
                next_state, "clarify", "\n".join(reply), tuple(sourced.values()),
                Decision(
                    "missing_facts", "仍缺少会影响当前答案的用户事实，追问已有原文依据的关键条件。",
                    missing_fields, missing_references, unresolved,
                ),
            )
        if question and not question_supported:
            reply.append("本轮追问缺少对应版本的指南原文依据，需核对后确认。")
        elif question and user_unknown:
            reply.append("这项信息仍需确认。您核实后可以补充，我会接着判断。")
        if missing_references and not (unsupported_statements or (question and not question_supported)):
            reply.append("部分判断的原文依据仍需核对。")

        if missing_references or unsupported_statements or (question and not question_supported):
            reason = "missing_evidence"
            explanation = "本轮判断或追问的原文依据未齐备，先核对证据并保留已知事实。"
        elif assessment.unresolved or (not assessment.statements and not question):
            reason = "knowledge_gap"
            explanation = "当前规则或指南尚不足以支持完整答复，需要核实知识覆盖范围。"
        elif question:
            reason = "user_unknown"
            explanation = "用户表示暂时不清楚上轮所问条件，保留未知状态并停止重复追问。"
        else:
            reason = "ready"
            explanation = "当前目标已有规则结论，且对应原文已取回，可以回答并停止本轮追问。"
        return Turn(
            next_state, "answer" if reason == "ready" else "partial",
            "\n".join(reply) or "当前没有足够依据确定答复。", tuple(sourced.values()),
            Decision(reason, explanation, missing_fields, missing_references, unresolved),
        )
