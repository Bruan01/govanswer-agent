"""Curated facts, eligibility conditions and material triggers for the 12 guides.

Design notes
------------
* Conditions are small 3-valued boolean expressions over *facts* (user inputs).
* Every condition / trigger has an *evidence field* pointing back into the raw
  guide JSON.  The build script verifies the quote is really present there.
* Material triggers are separate ``material_trigger`` conditions so that a
  material can become required/not-needed/unknown when the user changes a fact.
"""

from typing import Any, Dict, List

TRUE = True
FALSE = False


def EQ(fact: str, value: Any) -> Dict[str, Any]:
    return {"op": "eq", "fact": fact, "value": value}


def IN(fact: str, values: List[Any]) -> Dict[str, Any]:
    return {"op": "in", "fact": fact, "values": list(values)}


def GE(fact: str, value: int) -> Dict[str, Any]:
    return {"op": ">=", "fact": fact, "value": value}


def LT(fact: str, value: int) -> Dict[str, Any]:
    return {"op": "<", "fact": fact, "value": value}


def AND(*args: Dict[str, Any]) -> Dict[str, Any]:
    return {"op": "and", "args": list(args)}


def OR(*args: Dict[str, Any]) -> Dict[str, Any]:
    return {"op": "or", "args": list(args)}


def NOT(arg: Dict[str, Any]) -> Dict[str, Any]:
    return {"op": "not", "arg": arg}


def COND(condition_id: str) -> Dict[str, Any]:
    return {"condition": condition_id}


def _fact(name, question, type_, choices=None, unit=None):
    item: Dict[str, Any] = {"name": name, "question": question, "type": type_}
    if choices:
        item["choices"] = choices
    if unit:
        item["unit"] = unit
    return item


# ---------------------------------------------------------------------------
# Fact definitions (union over the twelve matters)
# ---------------------------------------------------------------------------
FACTS: Dict[str, Dict[str, Any]] = {
    # FS-001 失业保险金
    "insurance_year_met": _fact("累计缴费满一年", "累计缴纳失业保险费是否已满一年？", "bool"),
    "insurance_months": _fact("累计缴纳失业保险月数", "您失业前累计缴纳失业保险费多少个月？（满一年为12个月）", "int", unit="月"),
    "has_remaining_benefit_period": _fact("有未领完的失业保险金期限", "您之前失业金还有没领完的领取期限吗？", "bool"),
    "involuntary_job_loss": _fact("非因本人意愿中断就业", "您上一次工作是因为被裁员、辞退、合同到期不续签等非本人意愿原因结束的吗？", "bool"),
    "unemployment_registered": _fact("已办理失业登记", "您已经办理失业登记了吗？", "bool"),
    "seeking_work": _fact("有求职要求", "您目前有求职要求或求职打算吗？", "bool"),
    "insurance_type": _fact("失业保险参保身份", "您以什么身份参加失业保险？", "enum", [
        {"value": "employee", "label": "单位职工"},
        {"value": "flexible", "label": "灵活就业人员"},
    ]),
    "has_termination_document": _fact("能提供解除/终止劳动关系证明", "您能提供原单位解除或终止劳动关系的证明吗？", "bool"),
    "uses_commitment": _fact("选择告知承诺方式", "您是否选择按指南填写告知承诺书？", "bool"),
    "card_usable": _fact("社保卡可正常使用", "您的社会保障卡目前可以正常使用吗？", "bool"),
    "high_risk_situation": _fact("存在高风险情形", "是否存在最后参保单位缴费时间不超过6个月、同一单位当月10人及以上申领等高风险情形？（不确定可留空）", "bool"),
    "application_actor": _fact("办理人", "这次是本人办理，还是委托他人代办？", "enum", [
        {"value": "self", "label": "本人办理"},
        {"value": "delegate", "label": "委托他人代办"},
    ]),
    "is_veteran": _fact("退役军人", "申请人是否是退役军人？", "bool"),
    # FS-002 出生医学证明
    "birth_setting": _fact("出生地点", "孩子是在助产医疗机构内出生，还是在助产机构外出生？", "enum", [
        {"value": "facility", "label": "助产机构内出生"},
        {"value": "outside", "label": "助产机构外出生"},
    ]),
    "birth_in_guangdong": _fact("出生在广东省内", "孩子出生的助产机构在广东省内吗？", "bool"),
    "qualified_birth_facility": _fact("助产机构有资质", "这家助产机构有助产技术服务资质吗？", "bool"),
    "planned_registration_in_guangdong": _fact("拟在广东落户", "孩子计划在广东省内落户吗？", "bool"),
    "missing_parent_info": _fact("缺少父母信息", "孩子父母双方信息都能提供吗？缺的是哪一方？", "enum", [
        {"value": "none", "label": "双方信息都齐全"},
        {"value": "father", "label": "缺父亲信息"},
        {"value": "mother", "label": "缺母亲信息"},
    ]),
    "mother_info_verifiable": _fact("母亲信息可由医院核实", "孩子母亲的信息能由医院核实吗？", "bool"),
    "birth_application_actor": _fact("申领人", "这次由谁申领《出生医学证明》？", "enum", [
        {"value": "mother", "label": "母亲本人"},
        {"value": "father", "label": "父亲"},
        {"value": "delegate", "label": "其他人代领"},
    ]),
    # FS-003 / FS-011
    "in_guangdong": _fact("在广东省内", "您目前是在广东省内居住、就业、参加社会保险或享受公共服务吗？", "bool"),
    # FS-004 / FS-005
    "applicant_scope": _fact("申领人范围", "申请人属于哪类身份？", "enum", [
        {"value": "foshan_hukou", "label": "佛山市户籍居民"},
        {"value": "foshan_resident", "label": "在佛山居住的市外户籍居民"},
        {"value": "foshan_study", "label": "在佛山就学的市外户籍居民"},
        {"value": "foshan_work", "label": "在佛山就业的市外户籍居民"},
        {"value": "other", "label": "其他（含港澳台居民）"},
    ]),
    "age": _fact("年龄", "申请人多少周岁？", "int", unit="岁"),
    "within_3_months_of_16": _fact("年满16周岁后三个月内申领", "是否在年满16周岁之日起三个月内首次申领？", "bool"),
    "id_lost_or_damaged": _fact("居民身份证丢失或损坏", "您的居民身份证是丢失或损坏了吗？", "bool"),
    # FS-006 港澳台居民居住证
    "residence_card_reason": _fact("办理原因", "您办理港澳台居民居住证的原因是？", "enum", [
        {"value": "expired", "label": "有效期满"},
        {"value": "damaged", "label": "证件损坏难以辨认"},
        {"value": "address_changed", "label": "居住地变更"},
        {"value": "lost", "label": "证件丢失"},
        {"value": "other", "label": "其他"},
    ]),
    "has_travel_document": _fact("持有效港澳台居民出入境证件", "您持有有效的港澳居民来往内地通行证或台湾居民来往大陆通行证吗？", "bool"),
    # FS-007 出生医学证明补发
    "lost_birth_certificate": _fact("出生医学证明遗失", "您的《出生医学证明》是遗失了吗？", "bool"),
    # FS-008 补领婚姻登记证
    "in_marriage_registry_scope": _fact("属于婚姻登记处职能范围", "您的婚姻登记属于三水区婚姻登记处职能范围吗？", "bool"),
    "registered_and_maintained": _fact("仍维持婚姻登记状况", "当事人依法登记结婚/离婚，且现今仍维持该状况吗？", "bool"),
    "has_valid_id": _fact("持有有效身份证件", "当事人持有有效身份证件吗？", "bool"),
    "has_marriage_record": _fact("持有婚姻登记档案或电子档案", "当事人有加盖查档专用章的婚姻登记档案或可查到的电子档案吗？", "bool"),
    "in_person": _fact("当事人亲自到场", "当事人能亲自到婚姻登记处提出申请吗？", "bool"),
    "cert_type": _fact("补领证件类型", "是补领结婚证还是离婚证？", "enum", [
        {"value": "marriage", "label": "补领结婚证"},
        {"value": "divorce", "label": "补领离婚证"},
    ]),
    # FS-009 生育津贴
    "maternity_benefit_eligible": _fact("符合生育保险待遇条件", "您是否属于符合生育保险相关待遇的参保人？（以社保经办机构核定为准）", "bool"),
    "event_date_period": _fact("分娩/手术日期区间", "分娩、终止妊娠或计划生育手术是在2026年1月1日前还是之后？", "enum", [
        {"value": "before_2026", "label": "2026年1月1日前（不含当天）"},
        {"value": "from_2026", "label": "2026年1月1日后（含当天）"},
    ]),
    "insured_under_12_months": _fact("连续参保缴费不满12个月", "分娩/手术时连续参保缴费是否不满12个月？", "bool"),
    "employer_account_issue": _fact("单位无对公账户等", "单位没有对公账户，或需将津贴划入其他账户吗？", "bool"),
    "former_employer_proof_route": _fact("符合原单位注销证明的申领路径", "是否由个人按指南列明的单位变更或停止经营情形申领？", "bool"),
    "former_employer_deregistered": _fact("原单位已注销", "原单位是否已注销？", "bool"),
    # FS-010 灵活就业社保补贴
    "employment_difficulty": _fact("就业困难人员", "您属于就业困难人员吗？", "bool"),
    "applying_as_graduate": _fact("以毕业生身份申请", "是否以毕业2年内高校毕业生身份申请？", "bool"),
    "graduate_within_2_years": _fact("毕业2年内高校毕业生", "您是毕业2年内的高校毕业生吗？", "bool"),
    "flexible_employment_registered": _fact("以灵活就业类型登记就业", "您是否已向公共就业人才服务机构以灵活就业类型登记就业？", "bool"),
    "self_paid_insurance": _fact("以个人身份缴纳社保", "您是否以个人身份缴纳社会保险费？", "bool"),
    "hardship_registered_location": _fact("就业困难人员登记/认定地", "您就业困难人员的登记或认定是在哪里办理的？", "enum", [
        {"value": "in_city", "label": "本市办理"},
        {"value": "other_city", "label": "本省外市办理"},
        {"value": "none", "label": "未办理"},
    ]),
    # FS-011 就业登记
    "self_employed_or_flexible": _fact("自主创业或灵活就业", "您是通过自主创业或灵活就业形式实现就业的吗？", "bool"),
    "no_employer_relationship": _fact("未与用人单位建立劳动关系", "您目前未与用人单位建立劳动关系吗？", "bool"),
    "need_employment_certificate_book": _fact("需打印就业创业证", "您是否需要打印《就业创业证》？", "bool"),
    "need_print_record": _fact("需打印就业创业证信息记录", "您是否需要打印《就业创业证》信息记录？", "bool"),
    # FS-012 市外迁入
    "non_foshan_hukou": _fact("非佛山市户籍", "申请人是否是非佛山市户籍？", "bool"),
    "owns_property_in_foshan": _fact("在佛山有自有产权住宅", "申请人在佛山市有自有合法产权住宅房屋吗？", "bool"),
    "stable_employment_3y": _fact("在佛山稳定就业满3年", "申请人在佛山连续缴纳社保或连续经商满3年吗？", "bool"),
    "has_stable_residence": _fact("有合法稳定住所", "申请人在佛山有合法稳定住所（含租赁）吗？", "bool"),
    "gaoming_residence_half_year": _fact("高明区居住登记半年以上", "申请人在高明区办理居住登记且连续居住半年以上吗？", "bool"),
}


def _cond(cid, kind, label, expr, field="AUDIT_ITEM.ACCEPT_CONDITION", quote=None):
    item: Dict[str, Any] = {
        "id": cid,
        "kind": kind,
        "label": label,
        "expr": expr,
        "field": field,
    }
    if quote is not None:
        item["quote"] = quote
    return item


def _trigger(cid, material, label, expr, field, quote=None):
    item = {
        "id": cid,
        "kind": "material_trigger",
        "material": material,
        "label": label,
        "expr": expr,
        "field": field,
    }
    if quote is not None:
        item["quote"] = quote
    return item


# ---------------------------------------------------------------------------
# Per-matter rules.  ``conditions`` may contain blocking ``eligibility``
# conditions, informational ``notice`` conditions and material triggers.
# ---------------------------------------------------------------------------
RULES: Dict[str, Dict[str, Any]] = {
    # ------------------------------------------------------------------ FS-001
    "FS-001": {
        "eligibility": AND(COND("FS-001-C1"), COND("FS-001-C2"), COND("FS-001-C3")),
        "conditions": [
            _cond("FS-001-C1", "eligibility", "缴费满一年，或未满一年但有剩余领取期限",
                  OR(EQ("insurance_year_met", True), EQ("has_remaining_benefit_period", True))),
            _cond("FS-001-C2", "eligibility", "非因本人意愿中断就业",
                  EQ("involuntary_job_loss", True)),
            _cond("FS-001-C3", "eligibility", "已办理失业登记并有求职要求",
                  AND(EQ("unemployment_registered", True), EQ("seeking_work", True))),
            _trigger("FS-001-T1", "灵活就业人员失业保险待遇申请表", "以灵活就业身份参加失业保险",
                     EQ("insurance_type", "flexible"),
                     "AUDIT_MATERIAL[3].FILL_EXPLIAN"),
            _trigger("FS-001-T2", "广东省社会保险证明事项告知承诺书（失业保险申领）",
                     "无法提供解除/终止劳动关系证明时使用告知承诺书",
                     AND(EQ("has_termination_document", False), EQ("uses_commitment", True)),
                     "AUDIT_MATERIAL[5].ACCEPT_STAND"),
            _trigger("FS-001-T3", "解除或终止劳动关系证明材料", "提交解除或终止证明，无法提供时可选择告知承诺",
                     OR(EQ("has_termination_document", True),
                        AND(EQ("has_termination_document", False), EQ("uses_commitment", False))),
                     "AUDIT_MATERIAL[5].ACCEPT_STAND"),
            _trigger("FS-001-T4", "申请人银行存折或借记卡", "社保卡不可用",
                     EQ("card_usable", False), "AUDIT_MATERIAL[6].ACCEPT_STAND",
                     quote="需提供申请人本人的银行存折、借记卡"),
            _trigger("FS-001-T8", "高风险情形下的劳动关系证明资料", "存在高风险情形",
                     EQ("high_risk_situation", True), "AUDIT_MATERIAL[6].ACCEPT_STAND",
                     quote="证明劳动关系存续的相关有效材料"),
            _trigger("FS-001-T5", "个人委托书", "委托他人申领",
                     EQ("application_actor", "delegate"),
                     "AUDIT_MATERIAL[7].ACCEPT_STAND"),
            _trigger("FS-001-T6", "代办人身份证明、被委托人承诺书", "委托他人申领",
                     EQ("application_actor", "delegate"),
                     "AUDIT_MATERIAL[9].ACCEPT_STAND"),
            _cond("FS-001-N1", "notice", "退役军人材料的具体适用情形需核实",
                  EQ("is_veteran", True), "AUDIT_MATERIAL[10].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-002
    "FS-002": {
        "eligibility": OR(COND("FS-002-C1"), COND("FS-002-C2")),
        "conditions": [
            _cond("FS-002-C1", "eligibility", "在广东省内有资质的助产机构内出生",
                  AND(EQ("birth_setting", "facility"), EQ("birth_in_guangdong", True),
                      EQ("qualified_birth_facility", True))),
            _cond("FS-002-C2", "eligibility", "在助产机构外出生且拟在广东省内落户",
                  AND(EQ("birth_setting", "outside"), EQ("planned_registration_in_guangdong", True))),
            _trigger("FS-002-T1", "未提供新生儿父亲或母亲信息的，新生儿母亲或父亲应提供本人书面声明",
                     "未提供父亲或母亲信息",
                     OR(EQ("missing_parent_info", "father"), EQ("missing_parent_info", "mother")),
                     "AUDIT_MATERIAL[3].REMARK"),
            _trigger("FS-002-T2", "亲子鉴定证明", "机构外分娩，或机构内分娩且母亲信息无法核实、父亲申领",
                     OR(EQ("birth_setting", "outside"),
                        AND(EQ("birth_setting", "facility"), EQ("mother_info_verifiable", False),
                            EQ("birth_application_actor", "father"))),
                     "AUDIT_MATERIAL[4].FILL_EXPLIAN"),
            _trigger("FS-002-T3", "亲子关系声明", "机构外分娩",
                     EQ("birth_setting", "outside"),
                     "AUDIT_MATERIAL[5].FILL_EXPLIAN"),
            _trigger("FS-002-T4", "办理出生医学证明授权委托书", "非母亲本人申领",
                     IN("birth_application_actor", ["father", "delegate"]),
                     "AUDIT_MATERIAL[6].FILL_EXPLIAN"),
        ],
    },
    # ------------------------------------------------------------------ FS-003
    "FS-003": {
        "eligibility": COND("FS-003-C1"),
        "conditions": [
            _cond("FS-003-C1", "eligibility",
                  "在广东省内居住、就业、参加社会保险、享受公共服务的中国大陆居民、港澳台居民、外国人和华侨",
                  EQ("in_guangdong", True)),
        ],
    },
    # ------------------------------------------------------------------ FS-004
    "FS-004": {
        "eligibility": COND("FS-004-C1"),
        "conditions": [
            _cond("FS-004-C1", "eligibility",
                  "佛山市户籍居民，或在佛山居住、就业、就学的市外户籍居民（不含港澳台）",
                  IN("applicant_scope", ["foshan_hukou", "foshan_resident", "foshan_study", "foshan_work"])),
            _cond("FS-004-C2", "notice",
                  "年满16周岁应在满16周岁之日起三个月内申领；未满16周岁可自愿申领",
                  OR(LT("age", 16), EQ("within_3_months_of_16", True))),
            _trigger("FS-004-T1",
                     "未满16周岁由监护人携同前往申领的，提供监护人的居住信息、居民身份证、居民户口簿及亲属关系证明材料（如户口簿、出生证等）。",
                     "未满16周岁由监护人携带申领",
                     LT("age", 16),
                     "AUDIT_MATERIAL[2].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-005
    "FS-005": {
        "eligibility": COND("FS-005-C1"),
        "conditions": [
            _cond("FS-005-C1", "eligibility", "居民身份证丢失或损坏",
                  EQ("id_lost_or_damaged", True)),
            _cond("FS-005-C2", "notice", "未满16周岁由监护人携同前往申请补领",
                  LT("age", 16)),
            _trigger("FS-005-T1",
                     "未满16周岁由监护人携同前往申请补领的，提供监护人的居民身份证、居民户口簿及亲属关系证明（如户口簿、出生证等）",
                     "未满16周岁由监护人携带补领",
                     LT("age", 16),
                     "AUDIT_MATERIAL[3].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-006
    "FS-006": {
        "eligibility": AND(COND("FS-006-C1"), COND("FS-006-C2")),
        "conditions": [
            _cond("FS-006-C1", "eligibility",
                  "有效期满、损坏难以辨认或居住地变更可换领；丢失可补领",
                  IN("residence_card_reason", ["expired", "damaged", "address_changed", "lost"])),
            _cond("FS-006-C2", "eligibility", "换领补领时应交验本人港澳台居民出入境证件",
                  EQ("has_travel_document", True)),
            _trigger("FS-006-T1", "港澳居民居住证", "换领新证时应当交回原证",
                     IN("residence_card_reason", ["expired", "damaged", "address_changed"]),
                     "AUDIT_ITEM.ACCEPT_CONDITION"),
            _trigger("FS-006-T2", "对于地址变更换领的，提供地址变更的证明材料", "居住地变更换领",
                     EQ("residence_card_reason", "address_changed"),
                     "AUDIT_MATERIAL[5].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-007
    "FS-007": {
        "eligibility": COND("FS-007-C1"),
        "conditions": [
            _cond("FS-007-C1", "eligibility", "《出生医学证明》遗失后补发",
                  EQ("lost_birth_certificate", True)),
        ],
    },
    # ------------------------------------------------------------------ FS-008
    "FS-008": {
        "eligibility": AND(COND("FS-008-C1"), COND("FS-008-C2"), COND("FS-008-C3"),
                           COND("FS-008-C4"), COND("FS-008-C5")),
        "conditions": [
            _cond("FS-008-C1", "eligibility", "申请事项属于该婚姻登记处职能范围",
                  EQ("in_marriage_registry_scope", True)),
            _cond("FS-008-C2", "eligibility", "当事人依法登记结婚/离婚且现今仍维持该状况",
                  EQ("registered_and_maintained", True)),
            _cond("FS-008-C3", "eligibility", "当事人持有有效证件",
                  EQ("has_valid_id", True)),
            _cond("FS-008-C4", "eligibility", "持有加盖查档专用章的婚姻登记档案或电子档案",
                  EQ("has_marriage_record", True)),
            _cond("FS-008-C5", "eligibility", "当事人亲自到婚姻登记处提出申请并填写声明书",
                  EQ("in_person", True)),
            _trigger("FS-008-T1", "双人合影照片（补领结婚证）", "补领结婚证",
                     EQ("cert_type", "marriage"),
                     "AUDIT_MATERIAL[4].MATERIAL_NAME"),
            _trigger("FS-008-T2", "单人证件照片（补领离婚证）", "补领离婚证",
                     EQ("cert_type", "divorce"),
                     "AUDIT_MATERIAL[5].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-009
    "FS-009": {
        "eligibility": COND("FS-009-C1"),
        "conditions": [
            _cond("FS-009-C1", "eligibility",
                  "符合享受生育保险相关待遇的参保人（以社保经办机构核定为准）",
                  EQ("maternity_benefit_eligible", True)),
            _trigger("FS-009-T1", "信息采集表", "2026年1月1日前分娩/终止妊娠/手术",
                     EQ("event_date_period", "before_2026"),
                     "AUDIT_MATERIAL[1].FILL_EXPLIAN"),
            _trigger("FS-009-T2", "《佛山市生育保险信息采集表》", "2026年1月1日后分娩/终止妊娠/手术",
                     EQ("event_date_period", "from_2026"),
                     "AUDIT_MATERIAL[3].FILL_EXPLIAN"),
            _trigger("FS-009-T3",
                     "《授权委托书》/《佛山市生育津贴申领知情同意书》/用人单位情况说明",
                     "委托代办、连续参保不满12个月或单位账户有问题",
                     OR(EQ("application_actor", "delegate"),
                        EQ("insured_under_12_months", True),
                        EQ("employer_account_issue", True)),
                     "AUDIT_MATERIAL[5].FILL_EXPLIAN"),
            _cond("FS-009-N1", "notice", "原单位注销后仍需核对个人申领情形",
                  EQ("former_employer_deregistered", True), "AUDIT_MATERIAL[6].FILL_EXPLIAN"),
            _trigger("FS-009-T4", "原单位已注销的证明材料", "2026年前且符合指南所列个人申领情形",
                     AND(EQ("event_date_period", "before_2026"),
                         EQ("former_employer_proof_route", True)),
                     "AUDIT_MATERIAL[6].FILL_EXPLIAN"),
        ],
    },
    # ------------------------------------------------------------------ FS-010
    "FS-010": {
        "eligibility": AND(COND("FS-010-C1"), COND("FS-010-C2"), COND("FS-010-C3")),
        "conditions": [
            _cond("FS-010-C1", "eligibility", "属于就业困难人员或毕业2年内高校毕业生",
                  OR(EQ("employment_difficulty", True), EQ("graduate_within_2_years", True))),
            _cond("FS-010-C2", "eligibility", "已以灵活就业类型登记就业",
                  EQ("flexible_employment_registered", True)),
            _cond("FS-010-C3", "eligibility", "以个人身份缴纳社会保险费",
                  EQ("self_paid_insurance", True)),
            _trigger("FS-010-T1",
                     "属就业困难人员的：就业困难人员须在本省办理登记或认定。在本市办理登记或认定的不需提交材料；在本省外市办理登记或认定的需提交认定为就业困难人员的《就业创业证》",
                     "就业困难人员且在本省外市办理登记/认定",
                     AND(EQ("employment_difficulty", True), EQ("hardship_registered_location", "other_city")),
                     "AUDIT_MATERIAL[3].MATERIAL_NAME"),
            _trigger("FS-010-T2", "毕业证书（以毕业2年内高校毕业生身份申请时提供）；人社部门认为需要补充的其他佐证资料",
                     "以毕业2年内高校毕业生身份申请",
                     AND(EQ("graduate_within_2_years", True), EQ("applying_as_graduate", True)),
                     "AUDIT_MATERIAL[4].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-011
    "FS-011": {
        "eligibility": AND(COND("FS-011-C1"), COND("FS-011-C2")),
        "conditions": [
            _cond("FS-011-C1", "eligibility", "在广东省内以自主创业、灵活就业等形式实现就业",
                  AND(EQ("in_guangdong", True), EQ("self_employed_or_flexible", True))),
            _cond("FS-011-C2", "eligibility", "未与用人单位建立劳动关系",
                  EQ("no_employer_relationship", True)),
            _trigger("FS-011-T1", "2寸彩照一张（打印《就业创业证》需提供）", "需要打印《就业创业证》",
                     EQ("need_employment_certificate_book", True),
                     "AUDIT_MATERIAL[2].MATERIAL_NAME"),
            _trigger("FS-011-T2", "就业创业证（打印信息记录需提供）", "需要打印《就业创业证》信息记录",
                     EQ("need_print_record", True),
                     "AUDIT_MATERIAL[4].MATERIAL_NAME"),
        ],
    },
    # ------------------------------------------------------------------ FS-012
    "FS-012": {
        "eligibility": OR(COND("FS-012-C1"), COND("FS-012-C2"), COND("FS-012-C3")),
        "conditions": [
            _cond("FS-012-C1", "eligibility",
                  "非本市户籍，在本市持自有合法产权住宅房屋",
                  AND(EQ("non_foshan_hukou", True), EQ("owns_property_in_foshan", True))),
            _cond("FS-012-C2", "eligibility",
                  "非本市户籍，合法稳定就业满3年并有合法稳定住所",
                  AND(EQ("non_foshan_hukou", True), EQ("stable_employment_3y", True),
                      EQ("has_stable_residence", True))),
            _cond("FS-012-C3", "eligibility",
                  "非本市户籍，高明区居住登记且连续居住半年以上并有合法稳定住所",
                  AND(EQ("non_foshan_hukou", True), EQ("gaoming_residence_half_year", True),
                      EQ("has_stable_residence", True))),
            _trigger("FS-012-T1",
                     "最近连续3年以上且申请时正在参保的佛山市社会保障参保缴费记录，或连续3年以上且申请时正在我市经营的工商营业执照和工商部门的机读证明（在我市经营不同的公司、企业、个体商户，经商时间可累计。）",
                     "按稳定就业路径入户",
                     AND(EQ("stable_employment_3y", True), EQ("has_stable_residence", True)),
                     "AUDIT_MATERIAL[3].MATERIAL_NAME"),
        ],
    },
}

# Schema description used for documentation / summary output.
SCHEMA = {
    "entity_types": {
        "Matter": "政务服务事项（12 个）",
        "Department": "办理部门",
        "Material": "申请材料（含必要性、来源、受理标准）",
        "Condition": "受理/资格条件，或材料触发条件（material_trigger）",
        "Fact": "条件判断所依赖的用户事实字段（可三值：真/假/未知）",
        "Channel": "办理方式（网上/窗口/快递）",
        "LegalBasis": "法律依据条目（来自 LAW）",
    },
    "relation_types": {
        "HANDLED_BY": "Matter → Department",
        "REQUIRES_MATERIAL": "Matter → Material",
        "REQUIRES_CONDITION": "Matter → Condition（eligibility / notice）",
        "TRIGGERS_MATERIAL": "Condition(material_trigger) → Material",
        "USES_FACT": "Condition → Fact",
        "AVAILABLE_VIA": "Matter → Channel",
        "HAS_LEGAL_BASIS": "Matter → LegalBasis",
    },
    "condition_kinds": {
        "eligibility": "阻断性资格条件，参与事项 eligibility 判定",
        "notice": "提示性条件，不阻断资格",
        "material_trigger": "材料触发条件，决定材料 required/confirm/not_needed",
    },
}
