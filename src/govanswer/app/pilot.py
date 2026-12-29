"""Connect the pilot workflow to the interpreter, graph and pinned guide text."""

from typing import Optional

from ..contracts import Case, Interpretation, Reference
from ..interpretation import interpret_pending_matter, interpret_turn_for_workflow
from ..kg import evaluate_case as evaluate_graph
from ..retrieval import PilotEvidence
from ..retrieval.guides import PILOT_VERSIONS, REGION_CODE, SNAPSHOT_ID
from .workflow import Assessment, Question, Statement, Workflow


EMPLOYMENT = "FS-001"
BIRTH = "FS-002"

# Insertion order is the conversation's follow-up priority. Only fields the
# interpreter can collect are asked. The graph decides which ones are relevant.
QUESTIONS = {
    "birth_setting": "孩子是在助产医疗机构内出生，还是在助产机构外出生？",
    "birth_in_guangdong": "孩子出生的医疗机构在广东省内吗？",
    "qualified_birth_facility": "这家医疗机构有助产技术服务资质吗？",
    "planned_registration_in_guangdong": "孩子计划在广东省内落户吗？",
    "involuntary_job_loss": "您之前的工作是怎么结束的？",
    "insurance_months": "您失业前累计缴纳失业保险费满一年了吗？",
    "has_remaining_benefit_period": "以前还有没领完的失业保险金期限吗？",
    "unemployment_registered": "您已经办理失业登记了吗？",
    "seeking_work": "您目前有求职打算吗？",
    "last_insured_region": "您最后一次参加失业保险是在哪里？",
    "application_actor": "这次由申请人本人办理，还是委托他人办理？",
    "mother_info_verifiable": "孩子母亲的信息能由医院核实吗？",
    "missing_parent_info": "孩子父母双方的信息都能提供吗？缺的是哪一方？",
    "has_termination_document": "您能提供原单位解除或终止劳动关系的证明吗？",
    "uses_commitment": "您无法提供这份证明时，是否选择填写指南列出的告知承诺书？",
    "card_usable": "您的社保卡目前可以正常使用吗？",
    "insurance_type": "您是由单位参保，还是以灵活就业身份参保？",
}


def interpret_turn(text: str, case: Optional[Case]) -> Interpretation:
    return interpret_turn_for_workflow(text, case)


def _references(case: Case, rows) -> tuple[Reference, ...]:
    return tuple(sorted({
        Reference(source["line_start"], source["line_end"])
        for row in rows
        for source in row["sources"]
        if source["matter_id"] == case.matter
        and source["guide_version"] == PILOT_VERSIONS[case.matter]
        and source["region_code"] == REGION_CODE
    }))


def _query_graph(case: Case, goal: str):
    return evaluate_graph({
        "api_version": "1", "snapshot_id": SNAPSHOT_ID, "region_code": REGION_CODE,
        "matter_id": case.matter, "guide_version": PILOT_VERSIONS[case.matter],
        "goal": goal, "facts": dict(case.facts),
    })


def _question(case: Case, result) -> Optional[Question]:
    missing = {row["field"]: row for row in result["missing_facts"]}
    for field, prompt in QUESTIONS.items():
        if field in missing:
            if field == "involuntary_job_loss":
                if case.clarification == "options":
                    prompt = "还需要分清离职原因。是您主动辞职、合同到期，还是单位提出解除劳动关系？"
                elif case.clarification == "expiry":
                    prompt = "合同到期后，是单位决定不续签，还是您自己决定不续签？"
            if field == "application_actor" and case.matter == BIRTH:
                prompt = "由孩子母亲本人申领、父亲申领，还是由其他人代领？"
            nodes = tuple("COND-" + rule for rule in missing[field]["affects"] if rule.startswith("FS-"))
            return Question(field, prompt, _references(case, (missing[field],)), nodes)
    return None


def _eligibility(case: Case, result) -> Assessment:
    eligible = result["eligibility"]
    if eligible == "unknown":
        question = _question(case, result)
        return Assessment(question=question, unresolved="" if question else "这份指南的受理条件需要核实。")

    if eligible == "met":
        conditions = [row for row in result["conditions"] if row["state"] == "met"]
        text = "按您提供的情况，符合指南列出的申领条件，可以向最后参保地的社保经办机构申请。"
        if case.matter == BIRTH:
            text = f"按您提供的情况，符合指南列出的受理情形：{conditions[0]['name']}。"
    else:
        conditions = [row for row in result["conditions"] if row["state"] == "not_met"]
        text = "按您提供的情况，不符合这份指南列出的受理情形。请向办理窗口确认适用的申请路径。"
        if case.matter == EMPLOYMENT:
            text = "按您提供的情况，以下条件不满足：" + "、".join(row["name"] for row in conditions) + "。"
    nodes = tuple("COND-" + row["id"] for row in conditions)
    return Assessment((Statement(text, _references(case, conditions), nodes),), eligible=eligible == "met")


def _guide_statement(case: Case, row) -> Statement:
    text = row["text"]
    if case.goal == "method":
        methods = text.partition("：")[2].split(",")
        methods = "、".join(methods[:-1]) + "和" + methods[-1] if len(methods) > 1 else methods[0]
        text = f"指南列明的办理形式包括{methods}。"
    if case.goal == "location" and case.matter == EMPLOYMENT:
        region = case.facts.get("last_insured_region")
        text = "请向您最后参保地的社会保险经办机构申领。"
        if region == "佛山市三水区":
            text = "最后参保地在三水区，可以向三水区社会保险经办机构申请。"
    return Statement(text, _references(case, (row,)))


def _material_statement(case: Case, row) -> Statement:
    name = row["name"]
    text = {
        "MAT-FS-002-03": name + "。",
        "MAT-FS-002-06": "非母亲本人申领需提供母亲出具的委托书和领证人的身份证。",
    }.get(row["id"], f"需准备{name}。")
    if row["id"] == "MAT-FS-002-04":
        if case.facts.get("birth_setting") == "facility":
            text = "机构内出生、母亲信息无法核实且由父亲申领时，需提交父子亲子鉴定证明。"
        else:
            text = "助产机构外出生需提供亲子鉴定证明。"
    return Statement(text, _references(case, (row,)), (row["id"],))


def _materials(case: Case, result) -> Assessment:
    rows = result["materials"]
    statements = [_material_statement(case, row) for row in rows if row["state"] == "required"]
    excluded = [row for row in rows if row["state"] == "not_required"]
    excluded_nodes = tuple(row["id"] for row in excluded)
    if case.goal == "delegate_materials" and excluded:
        statements.append(Statement("本人办理时，委托书、代办人身份证明和承诺书不适用。", _references(case, excluded), excluded_nodes))
    if case.goal == "payment" and excluded:
        statements.append(Statement("按您说的社保卡状态，未触发补交本人银行存折或借记卡的情形。",
                                    _references(case, excluded), excluded_nodes))
    if case.goal == "paternity" and excluded:
        statements.append(Statement("按目前提供的情况，未触发这份指南列明的亲子鉴定证明情形。",
                                    _references(case, excluded), excluded_nodes))

    question = _question(case, result)
    gaps = result["knowledge_gaps"]
    if gaps:
        unresolved = "。".join(gap["description"] for gap in gaps) + "。替代材料或具体要求需向办理窗口确认。"
        return Assessment(tuple(statements), unresolved=unresolved, unresolved_references=_references(case, gaps))
    if question is None and case.goal == "materials":
        risk = [row for row in rows if row["id"] == "MAT-FS-001-06-risk" and row["state"] == "pending"]
        if risk:
            unresolved = "最后参保单位缴费时间不超过 6 个月等情形可能需要补充劳动关系材料，具体由经办机构核实。"
            return Assessment(tuple(statements), unresolved=unresolved, unresolved_references=_references(case, risk))
    return Assessment(tuple(statements), question)


def evaluate_case(case: Case) -> Assessment:
    if case.matter not in PILOT_VERSIONS:
        return Assessment(unresolved="当前规则没有覆盖这个事项。")

    # For a full birth-material checklist, first determine which intake route applies.
    if case.matter == BIRTH and case.goal == "materials":
        eligibility = _query_graph(case, "eligibility")
        if eligibility["status"] in {"ok", "needs_facts"} and eligibility["eligibility"] != "met":
            return _eligibility(case, eligibility)

    result = _query_graph(case, case.goal)
    if result["status"] in {"error", "unsupported"}:
        return Assessment(unresolved="当前事项、目标或会话事实未能完成规则查询，需核实后确认。")
    if case.goal == "eligibility":
        return _eligibility(case, result)
    if case.goal in {"method", "location"}:
        statements = tuple(_guide_statement(case, row) for row in result.get("statements", ()))
        return Assessment(statements, _question(case, result))
    return _materials(case, result)


def create_pilot_workflow() -> Workflow:
    return Workflow(
        PILOT_VERSIONS, interpret_turn, evaluate_case, PilotEvidence(),
        interpret_pending=interpret_pending_matter,
    )
