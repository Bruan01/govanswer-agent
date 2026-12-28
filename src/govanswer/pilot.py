"""Local adapters for the two pilot matters. Replace these at Workflow construction."""

from importlib.resources import files
import json
from typing import Optional

from .interpreter import interpret_pending_matter, interpret_turn_for_workflow
from .workflow import (
    Assessment, Case, Evidence, Interpretation, Question, Reference, Statement, Workflow,
)


PILOT_VERSIONS = {"FS-001": "50", "FS-002": "13"}
EMPLOYMENT = "FS-001"
BIRTH = "FS-002"
ELIGIBILITY = Reference(19, 19)
METHOD = Reference(9, 9)
MATERNAL_AUTHORIZATION = Reference(53, 57)
PATERNITY = Reference(41, 45)


def interpret_turn(text: str, case: Optional[Case]) -> Interpretation:
    """王毅的问题理解与改写实现（通过 v1 适配器对接 Workflow）。"""
    return interpret_turn_for_workflow(text, case)


def _ask(field: str, text: str, reference: Reference, *statements: Statement) -> Assessment:
    return Assessment(statements, Question(field, text, (reference,)))


def _employment_eligibility(case: Case) -> Assessment:
    facts = case.facts
    year_met = facts.get("insurance_year_met")
    if year_met is None and type(facts.get("insurance_months")) is int:
        year_met = facts["insurance_months"] >= 12
    remaining = facts.get("has_remaining_benefit_period")
    if year_met is True or remaining is True:
        contribution = True
    elif year_met is False and remaining is False:
        contribution = False
    else:
        contribution = None

    conditions = (
        (facts.get("involuntary_job_loss"), "本次失业未满足非因本人意愿中断就业的条件。",
         "involuntary_job_loss", "您之前的工作是怎么结束的？"),
        (contribution, "累计缴费未满一年，且没有剩余领取期限，缴费这一条件目前不满足。",
         "has_remaining_benefit_period" if year_met is False else "insurance_months",
         "以前还有没领完的失业保险金期限吗？" if year_met is False else "您失业前累计缴纳失业保险费满一年了吗？"),
        (facts.get("unemployment_registered"), "目前还没办理失业登记，这一条件未满足。",
         "unemployment_registered", "您已经办理失业登记了吗？"),
        (facts.get("seeking_work"), "按目前提供的情况，求职要求这一条件未满足。",
         "seeking_work", "您目前有求职打算吗？"),
    )
    for value, reason, _, _ in conditions:
        if value is False:
            return Assessment((Statement(reason, (ELIGIBILITY,)),), eligible=False)
    for value, _, field, prompt in conditions:
        if value is None:
            return _ask(field, prompt, ELIGIBILITY)
    return Assessment((Statement("按您提供的情况，符合指南列出的申领条件，可以向最后参保地的社保经办机构申请。", (ELIGIBILITY,)),), eligible=True)


def _employment_materials(case: Case) -> Assessment:
    facts = case.facts
    form = Statement("基础材料包括失业保险待遇申请表、社保卡或身份证，以及失业登记。", (Reference(23, 33), Reference(68, 72)))
    agency = Statement("委托办理需提供个人委托书、代办人身份证明和被委托人承诺书。", (Reference(62, 66), Reference(74, 80)))
    proof = Statement("解除或终止劳动关系证明材料需按指南准备，窗口核对原件并收复印件。", (Reference(43, 47),))
    pledge = Statement("无法提供解除或终止劳动关系证明时，可以按指南填写证明事项告知承诺书。", (Reference(49, 53),))
    bank = Statement("社保卡正在制卡、未激活或挂失补办时，需提供本人银行存折或借记卡。", (Reference(55, 59),))
    base = []
    if case.goal in ("materials", "delegate_materials"):
        actor = facts.get("application_actor")
        if actor == "delegate":
            base.append(agency)
        elif actor == "self" and case.goal == "delegate_materials":
            base.append(Statement("本人办理时，代办所需的委托书、代办人身份证明和承诺书不适用。", agency.references))
        elif actor is None:
            return _ask("application_actor", "这次由申请人本人办理，还是委托他人办理？",
                        Reference(62, 66), *((form,) if case.goal == "materials" else ()))
        if case.goal == "delegate_materials":
            return Assessment(tuple(base))
        base.insert(0, form)
        if facts.get("insurance_type") == "flexible":
            base.append(Statement("以灵活就业身份参保时，指南另列灵活就业人员失业保险待遇申请表。", (Reference(36, 41),)))

    if case.goal in ("materials", "proof"):
        has_proof = facts.get("has_termination_document")
        if has_proof is None:
            return _ask("has_termination_document", "您能提供原单位解除或终止劳动关系的证明吗？", Reference(43, 53), *base)
        base.append(proof if has_proof else pledge)
    if case.goal in ("materials", "payment") and facts.get("card_usable") is False:
        if case.goal == "payment":
            base.append(Statement("身份凭证可以用本人身份证。", (Reference(29, 33),)))
        base.append(bank)
    elif case.goal == "payment":
        if facts.get("card_usable") is True:
            base.append(Statement("按您说的社保卡状态，未触发指南中补交本人银行存折或借记卡的情形。", bank.references))
        else:
            return _ask("card_usable", "您的社保卡目前可以正常使用吗？", Reference(55, 59))
    if case.goal == "materials":
        return Assessment(tuple(base), unresolved="以上是已确认的材料。社保卡状态、参保身份或经办核验还可能影响补充材料。")
    return Assessment(tuple(base))


def _birth_conditions(case: Case) -> Assessment:
    facts = case.facts
    setting = facts.get("birth_setting")
    if setting is None:
        return _ask("birth_setting", "孩子是在助产医疗机构内出生，还是在助产机构外出生？", ELIGIBILITY)
    if setting == "outside":
        location = facts.get("planned_registration_in_guangdong")
        if location is None:
            return _ask("planned_registration_in_guangdong", "孩子计划在广东省内落户吗？", ELIGIBILITY)
        if not location:
            return Assessment((Statement("按您提供的情况，不符合本指南中机构外出生且拟在广东省落户的受理情形。", (ELIGIBILITY,)),), eligible=False)
        return Assessment((Statement("机构外出生且拟在广东省内落户，可以按这份指南提出申请。", (ELIGIBILITY,)),), eligible=True)

    region, qualified = facts.get("birth_in_guangdong"), facts.get("qualified_birth_facility")
    if region is False or qualified is False:
        return Assessment((Statement("按您提供的情况，不符合本指南中在广东省内有助产资质的医疗机构内出生这一情形。该组合的办理路径需向窗口确认。", (ELIGIBILITY,)),), eligible=False)
    for value, field, prompt in (
        (region, "birth_in_guangdong", "孩子出生的医疗机构在广东省内吗？"),
        (qualified, "qualified_birth_facility", "这家医疗机构有助产技术服务资质吗？"),
    ):
        if value is None:
            return _ask(field, prompt, ELIGIBILITY)
    return Assessment((Statement("在广东省内有资质的助产医疗机构出生，可以按这份指南提出申请。", (ELIGIBILITY,)),), eligible=True)


def _birth_materials(case: Case) -> Assessment:
    facts = case.facts
    setting, actor = facts.get("birth_setting"), facts.get("application_actor")
    materials = []
    if case.goal == "materials":
        materials.append(Statement("基础材料是出生医学证明首次签发申请表和有效身份证件。", (Reference(23, 33),)))
    if setting is None:
        return _ask("birth_setting", "孩子是在助产医疗机构内出生，还是在助产机构外出生？", ELIGIBILITY)
    if case.goal == "materials":
        eligibility = _birth_conditions(case)
        if eligibility.eligible is not True:
            return eligibility
    if setting == "outside":
        materials.append(Statement("助产机构外出生需提供亲子鉴定证明。", (PATERNITY,)))
        if case.goal == "materials":
            materials.append(Statement("助产机构外出生还需提交亲子关系声明。", (Reference(47, 51),)))

    if actor is None and (case.goal == "materials" or setting == "facility"):
        return _ask("application_actor", "由孩子母亲本人申领、父亲申领，还是由其他人代领？",
                    MATERNAL_AUTHORIZATION, *materials)
    if setting == "facility" and actor == "father":
        verifiable = facts.get("mother_info_verifiable")
        if verifiable is None:
            return _ask("mother_info_verifiable", "孩子母亲的信息能由医院核实吗？",
                        PATERNITY, *materials)
        if verifiable is False:
            materials.append(Statement("机构内出生、母亲信息无法核实且由父亲申领时，需提交父子亲子鉴定证明。", (PATERNITY,)))
    if actor in ("father", "delegate") and facts.get("has_authorization") is False:
        materials.append(Statement("指南同时列有非母亲本人申领时的委托书要求。", (MATERNAL_AUTHORIZATION,)))
        return Assessment(tuple(materials), unresolved="您说拿不到母亲的委托书。指南没有说明这种情况的替代材料，需向办理窗口确认。")
    if case.goal == "paternity":
        return Assessment(tuple(materials) or (
            Statement("按目前提供的情况，未触发这份指南列明的亲子鉴定证明情形。", (PATERNITY,)),
        ))
    if actor in ("father", "delegate"):
        materials.append(Statement("由他人代领需提供母亲出具的委托书和领证人的身份证。", (MATERNAL_AUTHORIZATION,)))
    missing_parent = facts.get("missing_parent_info")
    if missing_parent is None:
        return _ask("missing_parent_info", "孩子父母双方的信息都能提供吗？缺的是哪一方？", Reference(35, 39), *materials)
    if missing_parent in ("father", "mother"):
        side, applicant = ("父亲", "母亲") if missing_parent == "father" else ("母亲", "父亲")
        materials.append(Statement(f"未提供{side}信息时，孩子{applicant}需提交本人书面声明。", (Reference(35, 39),)))
    return Assessment(tuple(materials))


def evaluate_case(case: Case) -> Assessment:
    """范彬的本地占位实现。以当前事实计算条件与材料，并返回指南行号。"""
    if case.goal == "method":
        text = "指南列明的办理形式是网上办理。" if case.matter == BIRTH else "指南列明的办理形式包括网上办理、窗口办理和快递申请。"
        return Assessment((Statement(text, (METHOD,)),))
    if case.matter == EMPLOYMENT:
        if case.goal == "location":
            region = case.facts.get("last_insured_region")
            if not region:
                return _ask("last_insured_region", "您最后一次参加失业保险是在哪里？", ELIGIBILITY)
            if region == "佛山市三水区":
                return Assessment((Statement("最后参保地在三水，可以向三水区社会保险经办机构申请。", (Reference(5, 5), ELIGIBILITY)),))
            return Assessment((Statement("请向您最后参保地的社会保险经办机构申领。", (ELIGIBILITY,)),))
        return _employment_eligibility(case) if case.goal == "eligibility" else _employment_materials(case)
    if case.matter == BIRTH:
        return _birth_conditions(case) if case.goal == "eligibility" else _birth_materials(case)
    return Assessment(unresolved="当前规则没有覆盖这个事项。")


class PilotEvidence:
    """刘俊杰的本地占位实现。按已确认事项、版本和行号读取原文。"""

    def __init__(self) -> None:
        source = files("govanswer").joinpath("data").joinpath("pilot.jsonl").read_text(encoding="utf-8")
        self.documents = {doc["id"]: doc for doc in map(json.loads, source.splitlines())}

    def __call__(
        self, matter: str, version: str, query: str, references: tuple[Reference, ...],
    ) -> tuple[Evidence, ...]:
        doc = self.documents.get(matter)
        if doc is None or doc["version"] != version:
            return ()
        lines = doc["text"].splitlines()
        evidence = []
        for ref in references:
            if not 1 <= ref.start <= ref.end <= len(lines):
                continue
            section = next((line[3:] for line in reversed(lines[:ref.start]) if line.startswith("## ")), "")
            excerpt = "\n".join(lines[ref.start - 1:ref.end])
            evidence.append(Evidence(matter, version, doc["url"], section, ref, excerpt))
        return tuple(evidence)


def create_pilot_workflow() -> Workflow:
    return Workflow(
        PILOT_VERSIONS, interpret_turn, evaluate_case, PilotEvidence(),
        interpret_pending=interpret_pending_matter,
    )
