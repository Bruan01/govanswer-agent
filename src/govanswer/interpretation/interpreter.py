"""市民口语意图识别、事实抽取与检索改写模块。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import re
from typing import Any, Optional

from ..contracts import Case, Fact, Interpretation

API_VERSION = "1"
MAX_TEXT_LENGTH = 1000

MATTER_TITLES: dict[str, str] = {
    "FS-001": "失业保险金申领",
    "FS-002": "《出生医学证明》签发",
    "FS-003": "社会保障卡补领、换领、换发",
    "FS-004": "申领居民身份证",
    "FS-005": "补领居民身份证",
    "FS-006": "港澳台居民居住证补（换）领",
    "FS-007": "《出生医学证明》补发",
    "FS-008": "内地居民补领婚姻登记证",
    "FS-009": "生育津贴支付",
    "FS-010": "灵活就业社保补贴申领",
    "FS-011": "就业登记（个人就业登记）",
    "FS-012": "市外迁入-稳定居住就业",
}

VALID_GOALS: frozenset[str] = frozenset({
    "eligibility",
    "materials",
    "method",
    "location",
    "paternity",
    "delegate_materials",
    "proof",
    "payment",
})

# 与图谱和会话契约对齐的布尔型 / 非负整型字段
BOOL_FACT_FIELDS: frozenset[str] = frozenset({
    "involuntary_job_loss",
    "insurance_year_met",
    "has_remaining_benefit_period",
    "unemployment_registered",
    "seeking_work",
    "has_termination_document",
    "uses_commitment",
    "card_usable",
    "birth_in_guangdong",
    "qualified_birth_facility",
    "planned_registration_in_guangdong",
    "mother_info_verifiable",
    "has_authorization",
    "applicant_is_minor",
    "need_print_certificate",
})

NON_NEGATIVE_INT_FIELDS: frozenset[str] = frozenset({
    "insurance_months",
})

_CLAUSE_SPLIT_RE = re.compile(r"[，。；！？,;\n]+")
_DISMISS_CLAUSE_RE = re.compile(
    r"先不问|回头再问|不用(?:查|问)|暂(?:时)?不问|不问.{0,8}了"
)


@dataclass(frozen=True)
class FactUpdate:
    """单条结构化事实更新记录（对应 v1 契约的 fact_updates 元素）。"""

    field: str
    op: str  # 仅允许 "set" 或 "unset"
    value: Optional[Fact] = None
    is_correction: bool = False
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "op": self.op,
            "value": None if self.op == "unset" else self.value,
            "is_correction": self.is_correction,
            "quote": self.quote,
        }


def make_error(code: str, message: str, retryable: bool = False) -> dict[str, Any]:
    """构造符合 v1 契约的标准错误字典。"""
    return {
        "status": "error",
        "error": {
            "code": code,
            "message": message,
            "retryable": retryable,
        },
    }


def validate_request(request: Any) -> Optional[dict[str, Any]]:
    """校验 v1 请求参数。合法返回 None，非法返回标准错误字典。"""
    if not isinstance(request, Mapping):
        return make_error("invalid_request", "请求必须是字典/JSON 对象。")
    if request.get("api_version") != API_VERSION:
        return make_error(
            "unsupported_version", f"api_version 必须为 '{API_VERSION}'。"
        )
    text = request.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH:
        return make_error(
            "invalid_text", f"text 必须是 1 到 {MAX_TEXT_LENGTH} 字的非空字符串。"
        )
    context = request.get("context")
    if context is not None:
        if not isinstance(context, Mapping):
            return make_error("invalid_context", "context 必须为对象或 None。")
        facts = context.get("facts")
        if facts is not None and not isinstance(facts, Mapping):
            return make_error("invalid_context", "context.facts 必须为对象或 None。")
    return None


def build_v1_request(text: str, active_case: Optional[Case]) -> dict[str, Any]:
    """把主流程的 (text, Case) 打包成 v1 契约请求字典。"""
    if active_case is None:
        context: Optional[dict[str, Any]] = None
    else:
        context = {
            "matter_id": active_case.matter,
            "subject_id": active_case.subject,
            "goal": active_case.goal,
            "facts": dict(active_case.facts),
            "pending_field": active_case.pending,
        }
    return {
        "api_version": API_VERSION,
        "text": text,
        "context": context,
    }


def _validate_fact_value(field: str, value: Any) -> Fact:
    if field in BOOL_FACT_FIELDS:
        if type(value) is not bool:
            raise ValueError(f"布尔字段 '{field}' 只能是 True/False，不能是 {value!r}")
        return value
    if field in NON_NEGATIVE_INT_FIELDS:
        if type(value) is not int or value < 0:
            raise ValueError(f"非负整数字段 '{field}' 值非法：{value!r}")
        return value
    if not isinstance(value, (bool, int, str)):
        raise ValueError(f"字段 '{field}' 的值类型不支持：{type(value).__name__}")
    return value


def to_interpretation(
    v1_result: Mapping[str, Any], default_query: str = ""
) -> Interpretation:
    """把 v1 返回字典翻译成主流程 Workflow 认识的 Interpretation 对象。"""
    if v1_result.get("status") == "error":
        return Interpretation(query=default_query)

    facts: dict[str, Optional[Fact]] = {}
    for item in v1_result.get("fact_updates") or ():
        field = item.get("field")
        op = item.get("op")
        if not isinstance(field, str) or not field:
            raise ValueError("fact_updates 中的 field 必须是非空字符串")
        if op == "unset":
            if item.get("value") is not None:
                raise ValueError(f"unset 操作的 value 必须为 None：{item.get('value')!r}")
            facts[field] = None
        elif op == "set":
            facts[field] = _validate_fact_value(field, item.get("value"))
        else:
            raise ValueError(f"不支持的 fact_updates op：{op!r}")

    goal = v1_result.get("goal")
    if goal is not None and goal not in VALID_GOALS:
        raise ValueError(f"不支持的咨询目标 goal：{goal!r}")

    candidates = tuple(v1_result.get("matter_candidates") or ())
    rewritten = v1_result.get("rewritten_query") or ""
    query = rewritten.strip() if isinstance(rewritten, str) else ""
    subject = v1_result.get("subject_id")
    cannot_confirm = bool(v1_result.get("cannot_confirm", False))
    matter_question = str(v1_result.get("matter_question") or "")

    return Interpretation(
        candidates=candidates,
        goal=goal,
        facts=facts,
        query=query or default_query,
        subject=subject,
        cannot_confirm=cannot_confirm,
        matter_question=matter_question,
        dialogue_act=v1_result.get("dialogue_act", ""),
    )


def _active_text(text: str) -> str:
    """剔除“先不问了/回头再问”等弃问子句，保留当前真正要咨询的内容。"""
    clauses = [clause.strip() for clause in _CLAUSE_SPLIT_RE.split(text) if clause.strip()]
    kept = [clause for clause in clauses if not _DISMISS_CLAUSE_RE.search(clause)]
    return "，".join(kept) if kept else text


def detect_matters(
    text: str, context: Optional[Mapping[str, Any]] = None
) -> tuple[tuple[str, ...], str, list[str]]:
    """识别候选事项 ID，返回 (candidates, matter_question, ambiguities)。"""
    active = _active_text(text)
    ctx_matter = context.get("matter_id") if context else None
    matches: list[tuple[int, int, tuple[str, ...], str, list[str]]] = []

    # 1. 出生医学证明：区分首次签发（FS-002）与遗失补发（FS-007）
    birth_match = re.search(
        r"出生(?:医学)?证明|出生证|孩子刚出生|新生儿|助产医院.{0,12}第一次开证明",
        active,
    )
    if birth_match:
        reissue = bool(
            re.search(r"补发|补办|补领|遗失|丢了|弄丢|掉了|找不到|泡坏|不见了|以前开过", active)
        )
        first_issue = bool(
            re.search(
                r"(?:首次|第一次).{0,8}(?:开|领|办|申请|签发)|首次签发|之前没开过|以前没开过|没开过|刚出生|刚在.{0,10}医院生",
                active,
            )
        )
        if reissue:
            matches.append((3, birth_match.start(), ("FS-007",), "", []))
        elif first_issue:
            matches.append((3, birth_match.start(), ("FS-002",), "", []))
        elif ctx_matter in ("FS-002", "FS-007"):
            matches.append((3, birth_match.start(), (ctx_matter,), "", []))
        else:
            matches.append((
                3,
                birth_match.start(),
                ("FS-002", "FS-007"),
                "请问是第一次申领《出生医学证明》，还是已经签发、现在需要补发？",
                ["未明确《出生医学证明》是首次签发（FS-002）还是遗失补发（FS-007）"],
            ))

    # 2. 失业保险金申领（FS-001）
    emp_match = re.search(
        r"失业(?:保险金|保险|金|补助)|没工作了|失业了|解除(?:劳动关系)?证明",
        active,
    )
    if emp_match:
        matches.append((3, emp_match.start(), ("FS-001",), "", []))

    # 3. 社会保障卡补领、换领、换发（FS-003）
    # 注意：若当前正处于 FS-001 且在说社保卡“正在补办/用银行卡代替”，不误切到 FS-003
    card_match = re.search(r"社会保障卡|社保卡", active)
    is_fs001_payment_note = ctx_matter == "FS-001" and bool(
        re.search(r"正在补办|制卡中|未激活|没激活|银行卡|存折", active)
    )
    if card_match and not is_fs001_payment_note:
        matches.append((3, card_match.start(), ("FS-003",), "", []))

    # 4. 居民身份证：区分首次申领（FS-004）与丢失/损坏补领（FS-005）
    # 用 [^，。；！？,;] 禁止跨逗号/句号匹配，避免“社保卡正在补办，身份证在手”误判成补办身份证
    id_card_match = re.search(
        r"(?:首次|第一次|首申|申领|办理|办|补领|补办|没办过)[^，。；！？,;]{0,6}(?:居民)?身份证"
        r"|(?:居民)?身份证[^，。；！？,;]{0,12}(?:丢|掉|不见|遗失|坏|摔裂|损坏|消磁|补领|补办|申领|怎么办|办理|要带什么|准备什么)",
        active,
    )
    if id_card_match:
        id_reissue = bool(
            re.search(r"补领|补办|丢|掉|不见|遗失|摔裂|损坏|坏了|消磁", active)
        )
        id_first = bool(
            re.search(r"首次|第一次|首申|没办过|还没办过|刚满16|申领居民身份证", active)
        )
        if id_reissue and not id_first:
            matches.append((3, id_card_match.start(), ("FS-005",), "", []))
        elif id_first:
            matches.append((3, id_card_match.start(), ("FS-004",), "", []))
        elif ctx_matter in ("FS-004", "FS-005"):
            matches.append((3, id_card_match.start(), (ctx_matter,), "", []))
        else:
            matches.append((
                3,
                id_card_match.start(),
                ("FS-004", "FS-005"),
                "请问您是首次申领居民身份证，还是证件丢失/损坏后需要补领？",
                ["未明确居民身份证是首次申领（FS-004）还是补领（FS-005）"],
            ))

    # 5. 港澳台居民居住证补（换）领（FS-006）
    hmt_match = re.search(r"(?:港澳台|香港|澳门|台湾).{0,8}居住证", active)
    if hmt_match:
        matches.append((4, hmt_match.start(), ("FS-006",), "", []))

    # 6. 内地居民补领婚姻登记证（FS-008）
    marriage_match = re.search(r"婚姻登记证|结婚证|离婚证", active)
    if marriage_match:
        matches.append((3, marriage_match.start(), ("FS-008",), "", []))

    # 7. 生育津贴支付（FS-009）
    maternity_match = re.search(r"生育津贴|生育保险.{0,8}(?:津贴|报销|待遇)", active)
    if maternity_match:
        matches.append((3, maternity_match.start(), ("FS-009",), "", []))

    # 8. 灵活就业社保补贴申领（FS-010）
    subsidy_match = re.search(r"灵活就业.{0,6}(?:社保)?补贴|社保补贴", active)
    if subsidy_match:
        matches.append((4, subsidy_match.start(), ("FS-010",), "", []))

    # 9. 就业登记（个人就业登记）（FS-011）
    job_reg_match = re.search(r"(?:个人)?就业登记", active)
    if job_reg_match:
        matches.append((3, job_reg_match.start(), ("FS-011",), "", []))

    # 10. 市外迁入-稳定居住就业（FS-012）
    # 注意：在 FS-002 语境下仅回答“三水落户”是拟落户地，不切到 FS-012
    move_in_match = re.search(
        r"市外迁入|户口迁入|外地户口.{0,8}迁入|户政入户|(?:申请|办理|在三水|在高明|直接)入户|迁入(?:佛山|三水|高明)",
        active,
    )
    if move_in_match and not birth_match:
        matches.append((3, move_in_match.start(), ("FS-012",), "", []))

    # 11. 明确不在 12 份指南范围内的常见政务事项（给 1 分，不覆盖 FS-006）
    other_match = re.search(r"居住证|驾驶证|护照|住房公积金", active)
    if other_match and not hmt_match:
        matches.append((1, other_match.start(), ("other",), "", []))

    if matches:
        matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        _, _, candidates, question, ambiguities = matches[0]
        return candidates, question, ambiguities

    # Interpret a short choice only within the set the user was asked about.
    pending_matters = tuple(context.get("matter_candidates") or ()) if context else ()
    if pending_matters:
        for first, replacement, replacement_words in (
            ("FS-002", "FS-007", r"补发|遗失补发|补办"),
            ("FS-004", "FS-005", r"补领|补办|换领"),
        ):
            if set(pending_matters) == {first, replacement}:
                if re.fullmatch(r"(?:是)?(?:第一次(?:办|开|申领)?|首次(?:签发|申领)?|首申)", active):
                    return (first,), "", []
                if re.fullmatch(r"(?:是)?" + "(?:" + replacement_words + ")", active):
                    return (replacement,), "", []
        return (), "", []

    # 13. 未提及新事项时，沿用当前会话事项；无上下文则如实返回空
    if isinstance(ctx_matter, str) and ctx_matter:
        return (ctx_matter,), "", []
    return (), "", []


def detect_goal(
    text: str,
    matter: Optional[str],
    context: Optional[Mapping[str, Any]] = None,
) -> Optional[str]:
    """识别本轮咨询目标（未明确表达目标时返回 None，由主流程沿用）。"""
    active = _active_text(text)
    ctx_goal = context.get("goal") if context else None

    if re.search(
        r"网上办|在线办|线上办|网上申领|网上申请|网上直接办|办理方式|办理形式|必须去派出所|必须跑窗口",
        active,
    ):
        return "method"

    if re.search(r"去哪|在哪.{0,6}(?:办|申请)|哪里(?:办|申请)|去三水办", active):
        return "location"

    if matter == "FS-001":
        if re.search(r"委托书|代办材料|代领材料|要加什么", active) or (
            ctx_goal == "delegate_materials" and re.search(r"那(?:几|三)样", active)
        ):
            return "delegate_materials"
        if re.search(r"解除(?:劳动关系)?证明|终止证明", active) and re.search(
            r"怎么办|这一项", active
        ):
            return "proof"
        if re.search(r"社保卡|银行卡|存折", active) and re.search(
            r"挂失|补办|丢了|制卡|未激活|没激活", active
        ) and re.search(r"怎么带|带什么|什么材料", active):
            return "payment"

    if matter == "FS-002" and ctx_goal == "materials" and re.search(r"代领|代办", active):
        return None

    if matter == "FS-002" and re.search(
        r"要.{0,5}(?:鉴定|验亲子)|做.{0,3}亲子鉴定|需要.{0,5}亲子", active
    ):
        return "paternity"

    if re.search(
        r"材料|准备(?:什么|哪些|啥)|带什么|带啥|要带|怎么带|填哪个表"
        r"|要交.{0,8}吗|需要(?:带|写|交).{0,10}吗|还要带.{0,10}吗"
        r"|要.{0,8}委托书吗|需要什么手续",
        active,
    ):
        return "materials"

    if re.search(
        r"能不能|能否|能.{0,22}(?:领|申请|申领|补办|补领|换领|办理|入户|落户|随迁|办吗|办不|办一张)"
        r"|(?:申请|申领)吗|必须.{0,10}一起去吗|怎么.{0,8}办",
        active,
    ):
        return "eligibility"

    return None


def detect_subject(text: str) -> Optional[str]:
    """识别申请人主体（替谁办/替谁问）。注意：主体不等于办理人。"""
    active = _active_text(text)
    subject_patterns = (
        ("parents", r"(?:帮|替|给)(?:我)?父母"),
        ("mother", r"(?:帮|替|给)(?:我)?(?:妈|妈妈|母亲)|我(?:妈|妈妈|母亲)的"),
        ("father", r"(?:帮|替|给)(?:我)?(?:爸|爸爸|父亲)|我(?:爸|爸爸|父亲)的"),
        ("spouse", r"(?:帮|替|给)(?:我)?(?:老婆|妻子|媳妇|老公|丈夫|配偶)|我(?:老婆|妻子|老公|丈夫)(?:生完|的)"),
        ("self", r"我自己也(?:失业|要领)|问我自己的"),
    )
    for subject_id, pattern in subject_patterns:
        if re.search(pattern, active):
            return subject_id
    return None


_CORRECTION_CUE_RE = re.compile(
    r"更正|改一下|改成|说错了|记错了|其实|实际|最后还是|算了还是"
)
_UNCERTAIN_RE = re.compile(
    r"不(?:知道|记得|确定)|记不清|没查到|查不到|说不准|不(?:太)?清楚"
)
_UNSET_CUE_RE = re.compile(
    r"先不算|先取消|取消不算|撤回|先不按[^，。；！？,;]{0,6}算|先当没说"
)
_YES_NO_SHORT_RE = re.compile(
    r"^(?:是|对|有|能|可以|是的|对的|有的|没有|没有了|没了|不是|不能|不可以)[。！]?$"
)
_POSITIVE_SHORT_SET = frozenset({"是", "对", "有", "能", "可以", "是的", "对的", "有的"})

_UNSET_FIELD_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (r"代办|代领|本人|委托|谁去", ("application_actor",)),
    (r"缴费|月数|年限|交了|满一年", ("insurance_months", "insurance_year_met")),
    (r"离职原因|辞职|辞退|裁员|不续签", ("involuntary_job_loss",)),
    (r"失业登记|登记", ("unemployment_registered",)),
    (r"求职|找工作", ("seeking_work",)),
    (r"剩余|领完|领取期限", ("has_remaining_benefit_period",)),
    (r"解除(?:劳动关系)?证明|终止证明", ("has_termination_document",)),
    (r"告知承诺|承诺书", ("uses_commitment",)),
    (r"落户", ("planned_registration_in_guangdong",)),
    (r"父母信息|父亲信息|母亲信息", ("missing_parent_info",)),
)


def _quantity(value: str) -> int:
    if value.isascii():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二").replace("〇", "零")
    if "十" in value:
        tens, units = value.split("十")
        return 10 * (digits.index(tens) if tens else 1) + (
            digits.index(units) if units else 0
        )
    return digits.index(value)


def _duration_months(text: str) -> Optional[int]:
    number = (
        r"[0-9]{1,2}|[零一二两三四五六七八九]?十[一二三四五六七八九]?"
        r"|[一二两三四五六七八九]"
    )
    match = re.search(
        rf"(?:(?P<years>{number})\s*年(?:(?P<half>半)|(?P<extra>{number})\s*个?月)?"
        rf"|(?P<months>{number})\s*个?月)(?!龄)",
        text,
    )
    if not match:
        return None
    years = match.group("years")
    months = match.group("months") or match.group("extra")
    total = 12 * (_quantity(years) if years else 0)
    total += _quantity(months) if months else 0
    if match.group("half"):
        total += 6
    return total


def _add_update(
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
    has_correction_cue: bool,
    field: str,
    op: str,
    value: Optional[Fact],
    quote: str,
) -> None:
    if op == "unset":
        updates.append(FactUpdate(field, "unset", None, True, quote))
        return
    is_corr = has_correction_cue or (
        field in prev_facts and prev_facts[field] != value
    )
    updates.append(FactUpdate(field, "set", value, is_corr, quote))


def _extract_unsets(
    clauses: list[str],
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
) -> list[str]:
    """优先提取明确撤回子句，并从后续正常抽取中排除该子句。"""
    remaining: list[str] = []
    for clause in clauses:
        if not _UNSET_CUE_RE.search(clause):
            remaining.append(clause)
            continue
        matched_any = False
        for pattern, fields in _UNSET_FIELD_RULES:
            if re.search(pattern, clause):
                matched_any = True
                for field in fields:
                    _add_update(updates, prev_facts, True, field, "unset", None, clause)
        if not matched_any:
            remaining.append(clause)
    return remaining


def _extract_flags(
    clauses: list[str],
    flag_rules: tuple[tuple[str, str, str], ...],
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
    has_correction_cue: bool,
) -> None:
    for clause in clauses:
        for field, negative, positive in flag_rules:
            if negative and re.search(negative, clause):
                _add_update(
                    updates, prev_facts, has_correction_cue, field, "set", False, clause
                )
            elif positive and re.search(positive, clause):
                _add_update(
                    updates, prev_facts, has_correction_cue, field, "set", True, clause
                )


def _extract_fs001_facts(
    clauses: list[str],
    pending: Optional[str],
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
    has_correction_cue: bool,
) -> None:
    _extract_flags(
        clauses,
        (
            (
                "involuntary_job_loss",
                r"(?<!不是)(?<!没有)(?<!没)自己(?:主动)?辞职|(?<!不是)(?<!没有)(?<!没)主动离职|(?<!不是)(?<!没有)(?<!没)本人提出辞职",
                r"(?<!不是)(?<!并非)(?<!没被)(?<!未被)(?<!没有被)(?<!不是被)(?:单位|公司|老板)"
                r"[^，。；！？,;没未不非]{0,8}(?:裁员|不续签|不再续签|辞退|解除(?!劳动关系证明|证明))"
                r"|(?<!没有)(?<!不是)(?<!并非)(?<!没)(?<!未)被(?:公司)?(?:裁员|裁|辞退)",
            ),
            (
                "unemployment_registered",
                r"还没登记|没(?:有|去)?(?:办|做)(?:了)?(?:失业)?登记|未(?:办理)?失业登记",
                r"(?:办|做)(?:好|完|了)(?:失业)?登记|已(?:经)?(?:(?:办理?|做)(?:了)?(?:失业)?)?登记|(?:失业)?登记(?:已经)?办(?:好|完)?了",
            ),
            (
                "seeking_work",
                r"不(?:打算|想|准备|在)找工作|(?:没有|没)(?:在|想|打算)?找工作|没有求职(?:要求|打算)?|暂时不找工作",
                r"(?:正在|还在|一直在|也在|在|打算|准备|想)找工作|有求职(?:要求|打算)|正在求职",
            ),
            (
                "has_remaining_benefit_period",
                r"(?<!没)(?<!没有)(?<!未)领完了|(?:期限|以前|之前|上次)[^，。；！？,;]{0,8}(?<!没)(?<!未)用完|没有剩余|没有可领",
                r"还没领完|没领完|还(?:能|可|可以)领[^，。；！？,;]{0,8}个?月|还有(?:剩余)?(?:失业金|可领|领取期限)|还剩[^，。；！？,;]{0,8}个?月",
            ),
            (
                "uses_commitment",
                r"(?:不想|不愿|不打算|不选择|不填|不用)[^，。；！？,;]{0,6}(?:告知承诺|承诺书)",
                r"(?:选择|愿意|打算|我会)[^，。；！？,;]{0,8}(?:告知承诺|承诺书)",
            ),
            (
                "has_termination_document",
                r"(?:拿不到|不开|不给我开|不给开)[^，。；！？,;]{0,8}(?:解除|终止)(?:劳动关系)?证明"
                r"|(?:解除|终止)(?:劳动关系)?证明[^，。；！？,;]{0,5}(?:找不到|没开|没有)"
                r"|没有[^，。；！？,;]{0,6}(?:解除|终止)(?:劳动关系)?证明",
                r"(?:解除|终止)(?:劳动关系)?证明[^，。；！？,;]{0,6}(?:拿到|在手|已经有)"
                r"|(?:拿到|有)[^，。；！？,;]{0,8}(?:解除|终止)(?:劳动关系)?证明",
            ),
        ),
        updates,
        prev_facts,
        has_correction_cue,
    )

    for clause in clauses:
        if re.search(r"(?:没|未|不|不足|不到)满?一年|不够一年", clause) and (
            pending in ("insurance_months", "has_remaining_benefit_period")
            or "缴" in clause
            or "交" in clause
        ):
            _add_update(
                updates, prev_facts, True, "insurance_months", "unset", None, clause
            )
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "insurance_year_met",
                "set",
                False,
                clause,
            )

        payment = re.search(r"(?:累计|总共)?(?:缴(?:纳|费)?|交)(?:了|满)?\s*", clause)
        if payment:
            duration = _duration_months(clause[payment.end() :])
        elif (has_correction_cue and "insurance_months" in prev_facts
              and re.fullmatch(r"(?:只有|才|实际是|是)?[0-9一二两三四五六七八九十]{1,3}个?月", clause)):
            duration = _duration_months(clause)
        elif pending == "insurance_months" and re.match(
            r"^(?:有|满|就|才|只有|已经)?[0-9一二两三四五六七八九十]", clause
        ):
            duration = _duration_months(clause)
        else:
            duration = None
        if duration is not None and not re.search(
            r"[吗么？?]|没满|未满|不到|不满|不足|不够|最多|不确定", clause
        ):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "insurance_months",
                "set",
                duration,
                clause,
            )
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "insurance_year_met",
                "set",
                duration >= 12,
                clause,
            )

        if re.search(r"(?:社保卡|卡)[^，。；！？,;]{0,10}(?:挂失|丢了|遗失|补办|制卡中|未激活|没激活)", clause):
            _add_update(
                updates, prev_facts, has_correction_cue, "card_usable", "set", False, clause
            )
        elif re.search(
            r"(?:社保卡|卡)(?:是|已|现在)?(?:可以正常用|正常|已激活|激活了)", clause
        ):
            _add_update(
                updates, prev_facts, has_correction_cue, "card_usable", "set", True, clause
            )

        if re.search(r"灵活就业[^，。；！？,;]{0,8}(?:参保|身份|缴|交)", clause) or (
            pending == "insurance_type" and re.fullmatch(r"灵活就业(?:人员)?", clause)
        ):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "insurance_type",
                "set",
                "flexible",
                clause,
            )
        elif re.search(r"(?:公司|单位)(?:给我|代我|为我)?(?:参保|缴费)", clause) or (
            pending == "insurance_type" and re.fullmatch(r"单位职工|职工", clause)
        ):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "insurance_type",
                "set",
                "employee",
                clause,
            )

        if re.search(
            r"(?:最后|上家|末家)[^，。；！？,;]{0,24}(?:三水|佛山三水)|(?:三水|佛山三水)[^，。；！？,;]{0,16}给我参保",
            clause,
        ):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "last_insured_region",
                "set",
                "佛山市三水区",
                clause,
            )
        elif pending == "last_insured_region":
            if "三水" in clause:
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "last_insured_region",
                    "set",
                    "佛山市三水区",
                    clause,
                )
            elif re.search(r"外地|其他地区|省外|广州|深圳|禅城|顺德|南海|高明", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "last_insured_region",
                    "set",
                    "其他地区",
                    clause,
                )

        # 严格区分“替人打听/咨询”与“委托他人代办”
        is_inquiry_only = bool(re.search(r"(?:帮|替)[^，。；！？,;]{0,6}(?:打听|问|咨询|查)", clause))
        if not is_inquiry_only and re.search(
            r"代办|代领|委托(?!书)(?:他人|别人)?|替[^，。；！？,;]{0,6}(?:办|领|申领)"
            r"|帮[^，。；！？,;]{0,6}(?:重新)?(?:办|领|申领)|让[^，。；！？,;]{0,6}(?:办|领|代)",
            clause,
        ):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "application_actor",
                "set",
                "delegate",
                clause,
            )
        if re.search(r"本人(?:去|申请|办|领)|自己(?:去|申请|办|领)|亲自(?:去|办理|申领)", clause):
            _add_update(
                updates,
                prev_facts,
                has_correction_cue,
                "application_actor",
                "set",
                "self",
                clause,
            )


def _extract_fs002_facts(
    clauses: list[str],
    pending: Optional[str],
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
    has_correction_cue: bool,
) -> None:
    _extract_flags(
        clauses,
        (
            (
                "qualified_birth_facility",
                r"(?:没有|没|无|不具备)(?:助产)?资质",
                r"有助产资质|具有助产[^，。；！？,;]{0,8}资质|正规的助产|有资质的助产|医院(?:也|确实)?有资质",
            ),
            (
                "mother_info_verifiable",
                r"母亲[^，。；！？,;]{0,10}(?:无法|没法|不能)核实|(?:无法|没法|不能)核实[^，。；！？,;]{0,8}(?:母亲|孩子妈妈)",
                r"母亲[^，。；！？,;]{0,8}(?:可以|能)核实|(?:能|可以)核实[^，。；！？,;]{0,8}母亲",
            ),
            (
                "has_authorization",
                r"拿不到[^，。；！？,;]{0,8}委托书|没有[^，。；！？,;]{0,5}委托书",
                r"(?:有|拿到|已写)[^，。；！？,;]{0,6}委托书",
            ),
        ),
        updates,
        prev_facts,
        has_correction_cue,
    )

    birth_setting: Optional[str] = None
    actor_candidate: Optional[tuple[str, str, int]] = None  # (value, quote, priority)

    for clause in clauses:
        if re.search(r"在家[^，。；！？,;]{0,5}(?:出生|生的|生了)|助产机构外|院外出生|医院外出生|家里出生", clause):
            birth_setting = "outside"
            _add_update(
                updates, prev_facts, has_correction_cue, "birth_setting", "set", "outside", clause
            )
        elif re.search(r"医院[^，。；！？,;]{0,11}(?:出生|生的|生下来|分娩)|助产机构内|助产医院|院内出生", clause) or (
            pending == "birth_setting" and "医院" in clause
        ):
            birth_setting = "facility"
            _add_update(
                updates, prev_facts, has_correction_cue, "birth_setting", "set", "facility", clause
            )

        # 语序无关的办理人识别：显式代领(3) > 显式本人去办(2) > 仅自我身份介绍(1)
        if re.search(r"(?:姨妈|姐姐|家人|亲友|别人|其他人)[^，。；！？,;]{0,6}(?:代领|代办|去领|替)|代领|代办", clause):
            actor_candidate = ("delegate", clause, 3)
        elif re.search(r"(?:孩子)?(?:母亲|妈妈)[^，。；！？,;]{0,7}(?:本人|自己|亲自)", clause):
            if actor_candidate is None or actor_candidate[2] <= 2 or has_correction_cue:
                actor_candidate = ("mother", clause, 2)
        elif re.search(r"(?:孩子)?(?:父亲|爸爸)[^，。；！？,;]{0,8}(?:来|申|去|自己|亲自)[^，。；！？,;]{0,5}(?:领|办|证明)", clause):
            if actor_candidate is None or actor_candidate[2] <= 2 or has_correction_cue:
                actor_candidate = ("father", clause, 2)
        elif re.search(r"我是(?:孩子)?(?:母亲|妈妈)", clause):
            if actor_candidate is None:
                actor_candidate = ("mother", clause, 1)
        elif re.search(r"我是孩子(?:父亲|爸爸)", clause):
            if actor_candidate is None:
                actor_candidate = ("father", clause, 1)
        elif pending == "application_actor" and re.search(r"^母亲(?:本人|自己)?$", clause):
            actor_candidate = ("mother", clause, 2)

        if re.search(r"父母[^，。；！？,;]{0,6}(?:都齐|齐全|都有|都能提供)|双方信息齐", clause) or (
            pending == "missing_parent_info" and re.search(r"^(?:都齐|都有|齐全|都能提供)", clause)
        ):
            _add_update(
                updates, prev_facts, has_correction_cue, "missing_parent_info", "set", "none", clause
            )
        elif re.search(r"(?:父亲|爸爸)[^，。；！？,;]{0,6}(?:没填|未提供)|缺[^，。；！？,;]{0,4}父亲信息", clause):
            _add_update(
                updates, prev_facts, has_correction_cue, "missing_parent_info", "set", "father", clause
            )
        elif re.search(r"(?:母亲|妈妈)[^，。；！？,;]{0,6}(?:没填|未提供)|缺[^，。；！？,;]{0,4}母亲信息", clause):
            _add_update(
                updates, prev_facts, has_correction_cue, "missing_parent_info", "set", "mother", clause
            )

        if "落户" in clause or pending == "planned_registration_in_guangdong":
            if re.search(r"外省|省外|不在广东|广东以外", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "planned_registration_in_guangdong",
                    "set",
                    False,
                    clause,
                )
            elif re.search(r"广东|佛山|三水", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "planned_registration_in_guangdong",
                    "set",
                    True,
                    clause,
                )

        if pending == "mother_info_verifiable":
            if re.search(r"^(?:没法核实|无法核实|不能核实)", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "mother_info_verifiable",
                    "set",
                    False,
                    clause,
                )
            elif re.search(r"^(?:能核实|能|可以核实)$", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "mother_info_verifiable",
                    "set",
                    True,
                    clause,
                )

    if actor_candidate is not None:
        _add_update(
            updates,
            prev_facts,
            has_correction_cue,
            "application_actor",
            "set",
            actor_candidate[0],
            actor_candidate[1],
        )

    if birth_setting == "facility" or pending == "birth_in_guangdong":
        for clause in clauses:
            if "落户" in clause:
                continue
            if pending != "birth_in_guangdong" and not re.search(r"出生|生的|生下来|分娩|医院生", clause):
                continue
            if re.search(r"外省|省外|不在广东|广东以外", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "birth_in_guangdong",
                    "set",
                    False,
                    clause,
                )
            elif re.search(r"广东|佛山|三水", clause) and not re.search(
                r"不在广东|广东以外", clause
            ):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "birth_in_guangdong",
                    "set",
                    True,
                    clause,
                )


def _extract_other_matter_facts(
    matter: str,
    clauses: list[str],
    updates: list[FactUpdate],
    prev_facts: Mapping[str, Any],
    has_correction_cue: bool,
) -> None:
    """抽取 FS-003 ~ FS-012 的关键业务槽位。"""
    for clause in clauses:
        if matter == "FS-003":
            if re.search(r"丢|遗失|掉了|不见|找不到", clause):
                _add_update(
                    updates, prev_facts, has_correction_cue, "card_reason", "set", "lost", clause
                )
            elif re.search(r"消磁|刷不出|坏了|损坏|折断|磨损", clause):
                _add_update(
                    updates, prev_facts, has_correction_cue, "card_reason", "set", "damaged", clause
                )
            elif re.search(r"到期|换发|三代", clause):
                _add_update(
                    updates, prev_facts, has_correction_cue, "card_reason", "set", "replace", clause
                )
            if re.search(
                r"代办|代领|帮(?:她|他|我妈|我爸|父母)[^，。；！？,;]{0,6}(?:重新)?(?:办|领|补办|换领)"
                r"|替[^，。；！？,;]{0,6}(?:办|领)",
                clause,
            ):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "application_actor",
                    "set",
                    "delegate",
                    clause,
                )

        elif matter in ("FS-004", "FS-005"):
            if re.search(r"(?:刚满|年满|满了|已满)\s*16\s*(?:周)?岁|(?:1[6-9]|[2-9][0-9])\s*(?:周)?岁", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "applicant_is_minor",
                    "set",
                    False,
                    clause,
                )
            elif re.search(
                r"未满\s*16\s*(?:周)?岁|小学生|未成年|(?:^|[^0-9])(?:[1-9]|1[0-5])\s*(?:周)?岁",
                clause,
            ):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "applicant_is_minor",
                    "set",
                    True,
                    clause,
                )

        elif matter == "FS-008":
            if "结婚证" in clause:
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "marriage_doc_type",
                    "set",
                    "marriage",
                    clause,
                )
            elif "离婚证" in clause:
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "marriage_doc_type",
                    "set",
                    "divorce",
                    clause,
                )

        elif matter == "FS-009":
            # 2026-01-01 业务发生日期分界（FS-009 核心分支）
            if re.search(r"2026\s*年\s*1\s*月\s*1\s*日前", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "event_date_period",
                    "set",
                    "before_2026_01_01",
                    clause,
                )
            elif re.search(r"2026\s*年\s*1\s*月\s*1\s*日后", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "event_date_period",
                    "set",
                    "on_or_after_2026_01_01",
                    clause,
                )
            else:
                ym = re.search(r"(20[0-9]{2})\s*年", clause)
                if ym:
                    year = int(ym.group(1))
                    period = (
                        "before_2026_01_01" if year < 2026 else "on_or_after_2026_01_01"
                    )
                    _add_update(
                        updates,
                        prev_facts,
                        has_correction_cue,
                        "event_date_period",
                        "set",
                        period,
                        clause,
                    )
            if re.search(r"代办|委托", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "application_actor",
                    "set",
                    "delegate",
                    clause,
                )

        elif matter == "FS-010":
            if re.search(r"毕业生|刚毕业|应届", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "applicant_category",
                    "set",
                    "graduate",
                    clause,
                )
            elif "就业困难" in clause:
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "applicant_category",
                    "set",
                    "employment_difficulty",
                    clause,
                )

        elif matter == "FS-011":
            if re.search(r"不(?:需要|用)?打印[^，。；！？,;]{0,6}就业创业证", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "need_print_certificate",
                    "set",
                    False,
                    clause,
                )
            elif re.search(r"打印[^，。；！？,;]{0,6}就业创业证", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "need_print_certificate",
                    "set",
                    True,
                    clause,
                )

        elif matter == "FS-012":
            # 区分真实拟迁入区与仅作为参照提及的“高明区政策”
            dist_match = re.search(
                r"(?:在|迁入|落户)(?:佛山)?(三水|高明|禅城|南海|顺德)区?(?:买|租房|入户|落户|办)"
                r"|(?:迁入|入户)(?:佛山)?(三水|高明|禅城|南海|顺德)",
                clause,
            )
            if dist_match:
                district = (dist_match.group(1) or dist_match.group(2)) + "区"
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "target_district",
                    "set",
                    district,
                    clause,
                )
            if re.search(r"租房|租赁|没买房|没有房产", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "housing_type",
                    "set",
                    "rented",
                    clause,
                )
            elif re.search(r"买(?:了)?(?:商品)?房|自有[^，。；！？,;]{0,4}房|房产证|购房合同", clause):
                _add_update(
                    updates,
                    prev_facts,
                    has_correction_cue,
                    "housing_type",
                    "set",
                    "owned",
                    clause,
                )


def extract_facts(
    text: str,
    matter: Optional[str],
    context: Optional[Mapping[str, Any]] = None,
) -> tuple[list[FactUpdate], list[str], bool]:
    """抽取结构化事实更新、歧义说明与无法确认标记。"""
    active = _active_text(text)
    raw_clauses = [
        part.strip() for part in re.findall(r"[^，。；！？,;!?\n]+[？?]?", text)
        if part.strip() and not _DISMISS_CLAUSE_RE.search(part)
    ]
    ctx_matter = context.get("matter_id") if context else None
    prev_facts: Mapping[str, Any] = (
        context.get("facts") or {}
        if context and ctx_matter == matter
        else {}
    )
    pending = (
        context.get("pending_field")
        if context and ctx_matter == matter
        else None
    )
    has_correction_cue = bool(_CORRECTION_CUE_RE.search(active))

    updates: list[FactUpdate] = []
    ambiguities: list[str] = []
    cannot_confirm = False

    # 1. 先处理“不确定/不知道”子句：绝不标为 False，只记入 ambiguities 并置 cannot_confirm
    certain_clauses: list[str] = []
    for clause in raw_clauses:
        if _UNCERTAIN_RE.search(clause):
            cannot_confirm = True
            target_hint = f"（涉及待确认字段 {pending}）" if pending else ""
            ambiguities.append(f"用户无法确认事实{target_hint}：{clause}")
        else:
            certain_clauses.append(clause)

    def extract_segment(clauses):
        if matter == "FS-001":
            _extract_fs001_facts(clauses, pending, updates, prev_facts, has_correction_cue)
        elif matter == "FS-002":
            _extract_fs002_facts(clauses, pending, updates, prev_facts, has_correction_cue)
        elif matter in MATTER_TITLES:
            _extract_other_matter_facts(matter, clauses, updates, prev_facts, has_correction_cue)

    # A withdrawal divides the turn into segments, preserving spoken order.
    segment = []
    for clause in certain_clauses:
        withdrawals: list[FactUpdate] = []
        if not _extract_unsets([clause], withdrawals, prev_facts):
            extract_segment(segment)
            segment = []
            updates.extend(withdrawals)
        elif not re.search(r"是不是|有没有|是否|会不会", clause):
            segment.append(clause)
    extract_segment(segment)

    # Only resolve a short subject/verb fragment against a pending job-loss question.
    if matter == "FS-001" and pending == "involuntary_job_loss" and not any(u.field == pending for u in updates):
        for clause in certain_clauses:
            if re.fullmatch(
                r"(?:是)?(?:合同到期后)?(?:我(?:自己)?|自己|本人)(?:主动)?(?:提(?:出)?的|辞职|辞的|不续签)(?:了|的)?"
                r"|主动辞职(?:了|的)?", clause
            ):
                _add_update(updates, prev_facts, has_correction_cue, pending, "set", False, clause)
            elif re.fullmatch(r"(?:是)?(?:公司|单位|老板)(?:那边)?(?:提(?:出)?的|决定的)", clause):
                _add_update(updates, prev_facts, has_correction_cue, pending, "set", True, clause)

    # 4. 纯短答（是/不是/没有了）仅结合明确的布尔 pending_field 解析
    extracted_fields = {item.field for item in updates}
    stripped = text.strip()
    if (
        isinstance(pending, str)
        and pending in (BOOL_FACT_FIELDS - {"involuntary_job_loss"}) | {"insurance_months"}
        and pending not in extracted_fields
        and _YES_NO_SHORT_RE.fullmatch(stripped)
    ):
        val = stripped.strip("。！") in _POSITIVE_SHORT_SET
        field = "insurance_year_met" if pending == "insurance_months" else pending
        _add_update(updates, prev_facts, has_correction_cue, field, "set", val, stripped)

    return updates, ambiguities, cannot_confirm


_MATTER_REWRITE_ANCHORS: dict[str, str] = {
    "FS-001": "失业保险金申领 失业保险待遇",
    "FS-002": "《出生医学证明》签发 新生儿 医疗保健机构 助产机构",
    "FS-003": "社会保障卡补领、换领、换发 个人业务",
    "FS-004": "申领居民身份证 首次申领 居民户口簿",
    "FS-005": "补领居民身份证 丢失 损坏 居民身份证申领登记表",
    "FS-006": "港澳台居民居住证补（换）领 港澳台居民来往内地通行证",
    "FS-007": "《出生医学证明》补发 遗失补发 出生医学证明补发申请表",
    "FS-008": "内地居民补领婚姻登记证 婚姻登记档案",
    "FS-009": "生育津贴支付 生育保险 信息采集表",
    "FS-010": "灵活就业社保补贴申领 灵活就业社保补贴申请表",
    "FS-011": "就业登记（个人就业登记） 个人就业登记申请表",
    "FS-012": "市外迁入-稳定居住就业 申请入户 入户申请审批表",
}

_GOAL_REWRITE_TERMS: dict[str, str] = {
    "eligibility": "受理条件",
    "materials": "申请材料",
    "method": "办理形式 网上办理 窗口办理",
    "location": "办理地点与时间 经办机构",
    "paternity": "亲子鉴定证明 申请材料",
    "delegate_materials": "委托他人申领 个人委托书 代办人身份证明 被委托人承诺书",
    "proof": "解除或终止劳动关系证明 告知承诺书",
    "payment": "社会保障卡 银行存折 借记卡",
}


def _describe_facts_for_query(
    matter: str, facts: Mapping[str, Any]
) -> list[str]:
    """仅把用户已明确给出的事实转成规范检索词，绝不编造未知事实或丢掉否定语义。"""
    parts: list[str] = []
    if matter == "FS-001":
        if facts.get("involuntary_job_loss") is True:
            parts.append("非因本人意愿中断就业")
        elif facts.get("involuntary_job_loss") is False:
            parts.append("本人主动辞职")
        months = facts.get("insurance_months")
        if type(months) is int:
            parts.append(f"累计缴费{months}个月")
        if facts.get("insurance_year_met") is False:
            parts.append("缴费不满一年")
        if facts.get("has_remaining_benefit_period") is True:
            parts.append("仍有失业保险金领取期限")
        elif facts.get("has_remaining_benefit_period") is False:
            parts.append("无剩余领取期限")
        if facts.get("unemployment_registered") is True:
            parts.append("已办理失业登记")
        elif facts.get("unemployment_registered") is False:
            parts.append("未办理失业登记")
        if facts.get("has_termination_document") is False:
            parts.append("无法提供解除或终止劳动关系证明 告知承诺书")
        if facts.get("insurance_type") == "flexible":
            parts.append("灵活就业人员失业保险待遇申请表")
        if facts.get("card_usable") is False:
            parts.append("社保卡挂失补办 银行存折 借记卡")
        if facts.get("application_actor") == "delegate":
            parts.append("委托他人申领")
    elif matter == "FS-002":
        if facts.get("birth_setting") == "facility":
            parts.append("助产机构内出生")
        elif facts.get("birth_setting") == "outside":
            parts.append("助产机构外出生 亲子鉴定证明 亲子关系声明")
        if facts.get("mother_info_verifiable") is False:
            parts.append("母亲信息无法核实 父子亲子鉴定证明")
        if facts.get("application_actor") == "delegate":
            parts.append("非母亲本人申领 授权委托书")
        if facts.get("missing_parent_info") in ("father", "mother"):
            parts.append("未提供父亲或母亲信息 书面声明")
    elif matter == "FS-003":
        reason_map = {"lost": "丢失补领", "damaged": "损坏换领", "replace": "换发"}
        if facts.get("card_reason") in reason_map:
            parts.append(reason_map[facts["card_reason"]])
        if facts.get("application_actor") == "delegate":
            parts.append("他人代办")
    elif matter in ("FS-004", "FS-005"):
        if facts.get("applicant_is_minor") is True:
            parts.append("未满16周岁 监护人携同")
        elif facts.get("applicant_is_minor") is False:
            parts.append("年满十六周岁")
    elif matter == "FS-008":
        if facts.get("marriage_doc_type") == "marriage":
            parts.append("补领结婚证 双人合影照片")
        elif facts.get("marriage_doc_type") == "divorce":
            parts.append("补领离婚证 单人证件照片")
    elif matter == "FS-009":
        if facts.get("event_date_period") == "before_2026_01_01":
            parts.append("2026年1月1日前分娩 信息采集表")
        elif facts.get("event_date_period") == "on_or_after_2026_01_01":
            parts.append("2026年1月1日后分娩 佛山市生育保险信息采集表")
        if facts.get("application_actor") == "delegate":
            parts.append("代办 授权委托书")
    elif matter == "FS-010":
        if facts.get("applicant_category") == "graduate":
            parts.append("毕业2年内高校毕业生 毕业证书")
        elif facts.get("applicant_category") == "employment_difficulty":
            parts.append("就业困难人员 就业创业证")
    elif matter == "FS-011":
        if facts.get("need_print_certificate") is True:
            parts.append("打印就业创业证 2寸彩照")
    elif matter == "FS-012":
        if facts.get("target_district"):
            parts.append(str(facts["target_district"]))
        if facts.get("housing_type") == "owned":
            parts.append("自有合法产权住宅房屋")
        elif facts.get("housing_type") == "rented":
            parts.append("合法稳定住所 租赁")
    return parts


def rewrite_query(
    text: str,
    candidates: tuple[str, ...],
    goal: Optional[str],
    effective_facts: Mapping[str, Any],
    context: Optional[Mapping[str, Any]] = None,
) -> str:
    """结合事项、目标与已确认事实生成规范检索问句（不编造事实，不丢失否定）。"""
    active = _active_text(text).strip()
    if len(candidates) != 1 or candidates[0] not in MATTER_TITLES:
        return active or text.strip()

    matter = candidates[0]
    ctx_matter = context.get("matter_id") if context else None
    effective_goal = goal or (
        context.get("goal") if context and ctx_matter == matter else None
    )

    segments: list[str] = [_MATTER_REWRITE_ANCHORS[matter]]
    if effective_goal in _GOAL_REWRITE_TERMS:
        segments.append(_GOAL_REWRITE_TERMS[effective_goal])
    segments.extend(_describe_facts_for_query(matter, effective_facts))
    return " ".join(segments)


def _dialogue_act(text: str, has_context: bool) -> str:
    text = text.strip().rstrip("。！!？?～~").strip()
    if re.fullmatch(r"你好[呀啊嘛]?|您好[呀啊]?|哈[喽啰]|嗨|hi|hello|早上好|下午好|晚上好|在吗", text, re.IGNORECASE):
        return "greeting"
    if re.fullmatch(r"谢谢(?:你|您|啦)?|多谢|感谢(?:你|您)|辛苦了", text):
        return "thanks"

    question = re.sub(r"^(?:(?:你好|您好|请问)[，,！!\s]*)+", "", text)
    if re.fullmatch(r"(?:你|您)(?:是(?:谁|什么|什么助手|做什么的)|叫(?:什么|什么名字))(?:呀|啊)?", question):
        return "identity"
    if re.fullmatch(
        r"(?:你|您|这个助手|这个系统)?(?:可以|能|支持)(?:帮我)?(?:做|办|办理|查|查询)?(?:哪些|什么)(?:政务)?(?:事项|业务|服务|问题)?"
        r"|(?:你|您|这个助手|这个系统)(?:有)?(?:哪些|什么)功能"
        r"|(?:支持事项|服务范围|支持范围)(?:有(?:哪些|什么)|是什么)?"
        r"|(?:还有|除此之外(?:还)?)(?:哪些|什么)(?:办事)?(?:事项|业务|服务)"
        r"|除了(?:这[些几三]种|这些事项)(?:还)?(?:能|可以)(?:查|办)(?:什么|哪些(?:事项|业务))",
        question,
    ):
        return "capabilities"
    if not has_context:
        if re.fullmatch(r"我(?:可以|能)(?:做|办)(?:什么|哪些(?:事项|业务))", question):
            return "capabilities"
        if re.fullmatch(
            r"(?:就|只)有(?:这|那)?(?:[一二两三四五六七八九十几]+|[0-9]+)(?:种|类|项|个)(?:吗|么)?"
            r"|(?:还有|有没有)别的(?:吗|么)?",
            question,
        ):
            return "coverage_followup"
    return ""


def interpret_turn_v1(request: Mapping[str, Any]) -> dict[str, Any]:
    """方案 A（纯标准库规则+词典+上下文改写）的 v1 标准入口。"""
    error = validate_request(request)
    if error is not None:
        return error

    text = request["text"]
    context = request.get("context")
    dialogue_act = _dialogue_act(text, bool(context))
    if dialogue_act:
        context = None
    candidates, matter_question, matter_ambiguities = detect_matters(text, context)
    primary_matter = candidates[0] if candidates else None
    subject_id = detect_subject(text)
    if context and (
        context.get("matter_id") != primary_matter or
        (subject_id is not None and subject_id != (context.get("subject_id") or "self"))
    ):
        context = None
    goal = detect_goal(text, primary_matter, context)
    fact_updates, fact_ambiguities, cannot_confirm = extract_facts(
        text, primary_matter, context
    )

    # 仅用于生成上下文改写文本，不修改入参 context
    ctx_matter = context.get("matter_id") if context else None
    effective_facts: dict[str, Any] = (
        dict(context.get("facts") or {})
        if context and ctx_matter == primary_matter
        else {}
    )
    for upd in fact_updates:
        if upd.op == "unset":
            effective_facts.pop(upd.field, None)
        else:
            effective_facts[upd.field] = upd.value

    rewritten = rewrite_query(text, candidates, goal, effective_facts, context)
    ambiguities = matter_ambiguities + fact_ambiguities

    result: dict[str, Any] = {
        "status": "ok" if candidates else "no_match",
        "matter_candidates": list(candidates),
        "goal": goal,
        "subject_id": subject_id,
        "fact_updates": [upd.to_dict() for upd in fact_updates],
        "rewritten_query": rewritten,
        "ambiguities": ambiguities,
        "cannot_confirm": cannot_confirm,
    }
    if matter_question:
        result["matter_question"] = matter_question
    if dialogue_act:
        result["dialogue_act"] = dialogue_act
    return result


def interpret_turn_for_workflow(
    text: str, active_case: Optional[Case]
) -> Interpretation:
    """适配主流程 Workflow 的入口函数（方案 A）。"""
    # Interpret option numbers only against the specific prompt shown in this case.
    if (active_case and active_case.matter == "FS-001" and active_case.pending == "involuntary_job_loss"
            and active_case.clarification in {"options", "expiry"}):
        short = text.strip().rstrip("。！")
        expiry = active_case.clarification == "expiry"
        if re.fullmatch(r"第(?:一|二|三)(?:种|个)", short):
            options = ("公司不续签", "我不续签") if expiry else ("主动辞职", "合同到期", "单位提出解除劳动关系")
            index = "一二三".index(short[1])
            if index < len(options):
                text = options[index]
        elif re.fullmatch(r"(?:是)?(?:公司|单位|老板)(?:那边)?", short):
            text = "公司提出的"
        elif expiry and re.fullmatch(r"(?:是)?(?:我|我自己|自己|本人)", short):
            text = "我不续签"
    request = build_v1_request(text, active_case)
    v1_result = interpret_turn_v1(request)
    return to_interpretation(v1_result, default_query=text)


def interpret_pending_matter(text: str, candidates: tuple[str, ...]) -> Interpretation:
    request = {"api_version": API_VERSION, "text": text, "context": {"matter_candidates": candidates}}
    return to_interpretation(interpret_turn_v1(request), default_query=text)
