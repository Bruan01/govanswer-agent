"""Semantic tool arguments are suggestions. Only user text can change case facts."""

from dataclasses import replace
import re

from .interpreter import MATTER_TITLES, VALID_GOALS, detect_matters, extract_facts

TITLES = {**MATTER_TITLES, "FS-002": "出生医学证明首次签发"}


def resolve_service(workflow, state, text, arguments):
    parsed = workflow.interpret_current(text, state)
    suggested = arguments.get("matter_id")
    if not suggested:
        return parsed
    # Explicit choices, ambiguity and unsupported services outrank a model guess.
    explicit = detect_matters(text)[0]
    if parsed.candidates != (suggested,):
        if explicit or (state.ambiguous_candidates and (
                parsed.candidates or suggested not in state.ambiguous_candidates)):
            return parsed
        if state.ambiguous_candidates:
            # Re-check the short answer against the name of the document
            # being clarified, never against a model-written paraphrase.
            documents = {("FS-002", "FS-007"): "出生证明", ("FS-004", "FS-005"): "身份证"}
            document = documents.get(state.ambiguous_candidates)
            if not document or detect_matters(document + text)[0] != (suggested,):
                return parsed
        # A contextual reference can select a different matter. Re-extract only
        # from this turn, without pending questions or facts from the old case.
        updates, _, unknown = extract_facts(text, suggested)
        parsed = replace(parsed, candidates=(suggested,), facts={u.field: u.value for u in updates},
                         goal=None, cannot_confirm=unknown, dialogue_act="", query=text)
    goal = arguments.get("goal")
    if goal not in VALID_GOALS:
        goal = None
    return replace(parsed, goal=parsed.goal or goal, query=arguments.get("query") or parsed.query)


def job_loss_followup(case, parsed, text):
    """Narrow a vague answer once without turning it into an eligibility fact."""
    field = "involuntary_job_loss"
    if (case.matter != "FS-001" or case.pending != field or parsed.dialogue_act
            or parsed.candidates not in ((), (case.matter,)) or parsed.subject not in (None, case.subject)
            or parsed.goal not in (None, "eligibility") or field in parsed.facts):
        return ""
    if parsed.cannot_confirm:
        return "defer"
    if case.clarification not in ("expiry", "defer") and re.fullmatch(
            r"(?:(?:就是|是)?(?:劳动)?(?:合同)?(?:正常)?(?:到期|期满)(?:了|的)?(?:[，,]?没(?:有)?续签)?"
            r"|第二(?:种|个))[。！]?", text.strip()) and (
                not text.strip().startswith("第二") or case.clarification == "options"):
        return "expiry"
    return "defer" if case.clarification else "options"
