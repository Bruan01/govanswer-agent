"""Local adapters for the two pilot matters. Replace these at Workflow construction."""

from importlib.resources import files
import json
import re
from typing import Optional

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


def _quantity(value: str) -> int:
    if value.isascii():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        tens, units = value.split("十")
        return 10 * (digits.index(tens) if tens else 1) + (digits.index(units) if units else 0)
    return digits.index(value)


def _duration(text: str) -> Optional[int]:
    number = "[0-9]{1,2}|[零一二两三四五六七八九]?[十][一二三四五六七八九]?|[一二两三四五六七八九]"
    match = re.search(
        rf"(?:(?P<years>{number})\s*年(?:(?P<half>半)|(?P<extra>{number})\s*个?月)?"
        rf"|(?P<months>{number})\s*个?月)(?!龄)", text,
    )
    if not match:
        return None
    years, months = match["years"], match["months"] or match["extra"]
    return 12 * (_quantity(years) if years else 0) + (_quantity(months) if months else 0) + (6 if match["half"] else 0)


def _set_flags(facts: dict, text: str, flags) -> None:
    # Split explicit clauses in order so "没登记，后来办了" takes the latest value.
    for clause in re.split(r"[，。；、！？,;]", text):
        if re.search(r"不(?:知道|记得|确定)|记不清|没查到", clause):
            continue
        for field, negative, positive in flags:
            if negative and re.search(negative, clause):
                facts[field] = False
            elif re.search(positive, clause):
                facts[field] = True


def _employment_facts(text: str, pending: Optional[str]) -> dict:
    facts = {}
    _set_flags(facts, text, [
        ("involuntary_job_loss", r"(?<!不是)(?<!没有)自己(?:主动)?辞职|(?<!不是)主动离职|本人提出辞职",
         r"(?:单位|公司|老板).{0,8}(?:裁员|不续签|不再续签|辞退|解除)|被(?:裁员|辞退|公司辞退)"),
        ("unemployment_registered", r"还没登记|没(?:有|去)?(?:办|做)(?:了)?(?:失业)?登记|未(?:办理)?失业登记",
         r"(?:办|做)(?:好|完|了)(?:失业)?登记|已(?:经)?(?:(?:办理?|做)(?:了)?(?:失业)?)?登记|(?:失业)?登记(?:已经)?办(?:好|完)?了"),
        ("seeking_work", r"不(?:打算|想|准备|在)找工作|没有求职(?:要求|打算)?|暂时不找工作",
         r"(?:正在|还在|一直在|也在|在|打算|准备|想)找工作|有求职(?:要求|打算)|正在求职"),
        ("has_remaining_benefit_period", r"(?<!没)(?<!没有)(?<!未)领完了|(?:期限|以前|之前|上次).{0,8}(?<!没)(?<!未)用完|没有剩余|没有可领",
         r"还没领完|还(?:能|可|可以)领.{0,8}个?月|还有(?:剩余)?(?:失业金|可领|领取期限)|还剩.{0,8}个?月"),
        ("has_termination_document", r"拿不到.{0,8}(?:解除|终止)证明|(?:解除|终止)证明.{0,5}(?:找不到|没开|没有)|没有.{0,6}(?:解除|终止)证明",
         r"(?:解除|终止)证明.{0,6}(?:拿到|在手|已经有)|(?:拿到|有).{0,8}(?:解除|终止)证明"),
    ])
    if re.search(r"(?:没|未|不|不足|不到)满?一年|不够一年", text) and (
        pending in ("insurance_months", "has_remaining_benefit_period") or "缴" in text or "交" in text
    ):
        facts.update(insurance_months=None, insurance_year_met=False)
    for clause in re.split(r"[，。；、！？,;]", text):
        payment = re.search(r"(?:累计|总共)?(?:缴(?:纳|费)?|交)(?:了|满)?\s*", clause)
        if payment:
            duration = _duration(clause[payment.end():])
        elif pending == "insurance_months" and re.match(r"^(?:有|满|就|才|只有|已经)?[0-9一二两三四五六七八九十]", clause):
            duration = _duration(clause)
        else:
            duration = None
        if duration is not None and not re.search(r"[吗么？?]|没满|不到|不满|最多|不确定", clause):
            facts.update(insurance_months=duration, insurance_year_met=duration >= 12)
    if re.search(r"(?:社保卡|卡).{0,10}(?:挂失|补办|制卡中|未激活|没激活)", text):
        facts["card_usable"] = False
    if re.search(r"(?:社保卡|卡)(?:是|已|现在)?(?:可以正常用|正常|已激活|激活了)", text):
        facts["card_usable"] = True
    if re.search(r"灵活就业.{0,8}(?:参保|身份|缴)", text):
        facts["insurance_type"] = "flexible"
    elif re.search(r"(?:公司|单位)(?:给我|代我|为我)?(?:参保|缴费)", text):
        facts["insurance_type"] = "employee"
    if re.search(r"(?:最后|上家|末家).{0,24}(?:三水|佛山三水)|(?:三水|佛山三水).{0,16}给我参保", text):
        facts["last_insured_region"] = "佛山市三水区"
    elif pending == "last_insured_region":
        if re.search(r"三水", text):
            facts["last_insured_region"] = "佛山市三水区"
        elif re.search(r"外地|其他地区|省外|广州|深圳|禅城|顺德|南海|高明", text):
            facts["last_insured_region"] = "其他地区"
    if re.search(r"代办|代领|替.{0,7}(?:办|领)|帮.{0,7}(?:办|领)|委托|让.{0,7}(?:办|领)", text):
        facts["application_actor"] = "delegate"
    if re.search(r"本人(?:去|申请|办|领)|自己(?:去|申请|办|领)|亲自(?:去|办理|申领)", text):
        facts["application_actor"] = "self"
    return facts


def _birth_facts(text: str, pending: Optional[str]) -> dict:
    facts = {}
    if re.search(r"在家.{0,5}(?:出生|生的|生了)|助产机构外|院外出生|医院外出生|家里出生", text):
        facts["birth_setting"] = "outside"
    elif re.search(r"医院.{0,11}(?:出生|生的|分娩)|助产机构内|助产医院|院内出生", text) or (
        pending == "birth_setting" and "医院" in text
    ):
        facts["birth_setting"] = "facility"
    _set_flags(facts, text, [
        ("qualified_birth_facility", r"(?:没有|没|无|不具备)(?:助产)?资质",
         r"有助产资质|具有助产.{0,8}资质|正规的助产|有资质的助产|医院(?:也|确实)?有资质"),
        ("mother_info_verifiable", r"母亲.{0,10}(?:无法|没法|不能)核实|(?:无法|没法|不能)核实.{0,8}(?:母亲|孩子妈妈)",
         r"母亲.{0,8}(?:可以|能)核实|(?:能|可以)核实.{0,8}母亲"),
        ("has_authorization", r"拿不到.{0,8}委托书|没有.{0,5}委托书",
         r"(?:有|拿到|已写).{0,6}委托书"),
    ])
    if re.search(r"孩子(?:母亲|妈妈).{0,7}(?:本人|自己|亲自)|我是孩子(?:母亲|妈妈)", text):
        facts["application_actor"] = "mother"
    if re.search(r"(?:孩子|我(?:是)孩子)?(?:父亲|爸爸).{0,8}(?:来|申|去|自己|亲自).{0,5}(?:领|办|证明)|我是孩子爸爸", text):
        facts["application_actor"] = "father"
    if re.search(r"(?:姨妈|姐姐|家人|亲友|别人|其他人).{0,6}(?:代领|代办|去领|替)", text):
        facts["application_actor"] = "delegate"
    if re.search(r"父母.{0,6}(?:都齐|齐全|都有|都能提供)|双方信息齐", text) or (
        pending == "missing_parent_info" and re.search(r"^(?:都齐|都有|齐全|都能提供)", text)
    ):
        facts["missing_parent_info"] = "none"
    elif re.search(r"(?:父亲|爸爸).{0,6}(?:没填|未提供)|缺.{0,4}父亲信息", text):
        facts["missing_parent_info"] = "father"
    elif re.search(r"(?:母亲|妈妈).{0,6}(?:没填|未提供)|缺.{0,4}母亲信息", text):
        facts["missing_parent_info"] = "mother"
    if facts.get("birth_setting") == "facility" or pending == "birth_in_guangdong":
        if re.search(r"广东|佛山|三水", text) and not re.search(r"不在广东|广东以外", text):
            facts["birth_in_guangdong"] = True
        elif re.search(r"外省|省外|不在广东|广东以外", text):
            facts["birth_in_guangdong"] = False
    if "落户" in text or pending == "planned_registration_in_guangdong":
        if re.search(r"外省|省外|不在广东|广东以外", text):
            facts["planned_registration_in_guangdong"] = False
        elif re.search(r"广东|佛山|三水", text):
            facts["planned_registration_in_guangdong"] = True
    if pending == "mother_info_verifiable":
        if re.search(r"^(?:没法核实|无法核实|不能核实)", text):
            facts[pending] = False
        elif re.search(r"^(?:能核实|能|可以核实)[。！]?$", text):
            facts[pending] = True
    if pending == "application_actor" and re.search(r"^母亲(?:本人|自己)?[。！]?$", text):
        facts[pending] = "mother"
    return facts


def interpret_turn(text: str, case: Optional[Case]) -> Interpretation:
    """王毅的本地占位实现。用他的实际解析结果填 Interpretation。"""
    candidates = ()
    birth = re.search(r"出生(?:医学)?证明|孩子刚出生|新生儿|助产医院出生.{0,10}第一次开证明", text)
    employment = re.search(r"失业(?:保险|金)|没工作了|失业了|解除劳动关系证明|解除证明", text)
    if birth and (not employment or birth.start() > employment.start()):
        if re.search(r"补发|补领|遗失|弄丢", text) and not re.search(r"首次|第一次", text):
            candidates = ("FS-007",)
        elif re.search(r"(?:首次|第一次).{0,8}(?:开|领|办|申请)|首次签发|之前没开过|刚出生", text):
            candidates = (BIRTH,)
        elif not case or case.matter != BIRTH:
            candidates = (BIRTH, "FS-007")
    elif employment:
        candidates = (EMPLOYMENT,)
    elif re.search(r"^(?:是)?(?:第一次(?:办|开)?|首次(?:签发)?|补发|遗失补发)[。！]?$", text):
        candidates = ("FS-007" if re.search(r"补发", text) else BIRTH,)
    elif re.search(r"居住证|驾驶证|护照|住房公积金", text):
        candidates = ("other",)

    matter = candidates[0] if candidates else (case.matter if case else EMPLOYMENT)
    pending = case.pending if case and case.matter == matter else None
    facts = _birth_facts(text, pending) if matter == BIRTH else _employment_facts(text, pending)
    goal = None
    if re.search(r"网上办|在线办|线上办|办理方式", text):
        goal = "method"
    elif matter == EMPLOYMENT and re.search(r"去哪|在哪.{0,6}办|哪里办|去三水办", text):
        goal = "location"
    elif matter == EMPLOYMENT and (
        re.search(r"委托书|代办材料|代领材料|要加什么", text)
        or case and case.goal == "delegate_materials" and re.search(r"那(?:几|三)样", text)
    ):
        goal = "delegate_materials"
    elif matter == EMPLOYMENT and re.search(r"解除证明|终止证明", text) and re.search(r"怎么办|这一项", text):
        goal = "proof"
    elif matter == EMPLOYMENT and "card_usable" in facts and re.search(r"怎么带|带什么|什么材料", text):
        goal = "payment"
    elif matter == BIRTH and re.search(r"要.{0,5}(?:鉴定|验亲子)|需要.{0,5}亲子", text):
        goal = "paternity"
    elif re.search(r"材料|准备什么|带什么|要带|怎么带|需要什么手续", text):
        goal = "materials"
    elif re.search(r"能不能|能否|能领|能申请|能申领|申请吗|申领吗", text):
        goal = "eligibility"

    subject = None
    if matter == EMPLOYMENT:
        subject_patterns = {
            "parents": r"(?:帮|替|给)(?:我)?父母",
            "mother": r"(?:帮|替|给)(?:我)?(?:妈|母亲)",
            "father": r"(?:帮|替|给)(?:我)?(?:爸|父亲)",
            "self": r"我自己也(?:失业|要领)|问我自己的失业",
        }
        subject = next((name for name, pattern in subject_patterns.items() if re.search(pattern, text)), None)

    if pending and pending not in facts and (not candidates or candidates[0] == (case.matter if case else None)):
        yes_no = re.fullmatch(r"(?:是|对|有|能|可以|没有|没有了|不是|不能|不可以)[。！]?", text)
        if yes_no and pending in {
            "unemployment_registered", "seeking_work", "has_remaining_benefit_period",
            "qualified_birth_facility", "birth_in_guangdong", "planned_registration_in_guangdong",
            "mother_info_verifiable", "has_termination_document", "card_usable",
        }:
            facts[pending] = yes_no[0].strip("。！") in {"是", "对", "有", "能", "可以"}

    cannot_confirm = bool(re.search(r"不(?:记得|知道|确定)|记不清|没查到|查不到", text))
    return Interpretation(
        candidates, goal, facts, text, subject, cannot_confirm,
        "请问是第一次申领《出生医学证明》，还是已经签发、现在需要补发？" if len(candidates) > 1 else "",
    )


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
    return Workflow(PILOT_VERSIONS, interpret_turn, evaluate_case, PilotEvidence())
