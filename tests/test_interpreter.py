"""Unit tests for query understanding (Plan A & Plan B), dataset, and retrieval eval."""

from collections import Counter
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from govanswer.interpretation.interpreter import (
    API_VERSION,
    BOOL_FACT_FIELDS,
    MATTER_TITLES,
    NON_NEGATIVE_INT_FIELDS,
    VALID_GOALS,
    FactUpdate,
    build_v1_request,
    detect_goal,
    detect_matters,
    detect_subject,
    interpret_turn_for_workflow,
    interpret_turn_v1,
    make_error,
    to_interpretation,
    validate_request,
)
from govanswer.retrieval.knowledge import load_documents
from govanswer.interpretation.llm_interpreter import (
    interpret_turn_hybrid_v1,
    interpret_turn_llm_for_workflow,
    interpret_turn_llm_v1,
    parse_llm_payload,
)
from govanswer.interpretation.rewrite_eval import (
    DEFAULT_GUIDES_PATH,
    evaluate_nlu,
    evaluate_retrieval,
    load_query_dataset,
    strip_dirty_process_templates,
)
from govanswer.app.workflow import Case

DATASET_PATH = (
    Path(__file__).resolve().parents[1]
    / "data"
    / "foshan-week1"
    / "citizen_queries.jsonl"
)


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._raw = io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def read(self, *args, **kwargs):
        return self._raw.read(*args, **kwargs)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class TestInterpreterContracts(unittest.TestCase):
    def test_matter_titles_cover_all_12_guides(self):
        self.assertEqual(API_VERSION, "1")
        self.assertEqual(len(MATTER_TITLES), 12)
        self.assertEqual(MATTER_TITLES["FS-001"], "失业保险金申领")
        self.assertEqual(MATTER_TITLES["FS-002"], "《出生医学证明》签发")
        self.assertEqual(MATTER_TITLES["FS-006"], "港澳台居民居住证补（换）领")
        self.assertEqual(MATTER_TITLES["FS-012"], "市外迁入-稳定居住就业")

    def test_make_error_matches_v1_contract(self):
        result = make_error("invalid_input", "消息不能为空")
        self.assertEqual(
            result,
            {
                "status": "error",
                "error": {
                    "code": "invalid_input",
                    "message": "消息不能为空",
                    "retryable": False,
                },
            },
        )

    def test_validate_request_accepts_valid_and_rejects_bad_inputs(self):
        self.assertIsNone(validate_request({"api_version": "1", "text": "办社保卡"}))
        self.assertIsNone(
            validate_request({"api_version": "1", "text": "十个月", "context": None})
        )
        self.assertEqual(validate_request("not-a-dict")["error"]["code"], "invalid_request")
        self.assertEqual(
            validate_request({"api_version": "2", "text": "办社保卡"})["error"]["code"],
            "unsupported_version",
        )
        self.assertEqual(
            validate_request({"api_version": "1", "text": "   "})["error"]["code"],
            "invalid_text",
        )
        self.assertEqual(
            validate_request({"api_version": "1", "text": "好" * 1001})["error"]["code"],
            "invalid_text",
        )
        self.assertEqual(
            validate_request({"api_version": "1", "text": "你好", "context": []})["error"]["code"],
            "invalid_context",
        )

    def test_build_v1_request_packs_case_context(self):
        empty = build_v1_request("能领失业金吗？", None)
        self.assertEqual(empty, {"api_version": "1", "text": "能领失业金吗？", "context": None})

        case = Case(
            matter="FS-001",
            subject="self",
            goal="eligibility",
            facts={"insurance_months": 18},
            pending="involuntary_job_loss",
        )
        packed = build_v1_request("公司裁员了", case)
        self.assertEqual(packed["context"]["matter_id"], "FS-001")
        self.assertEqual(packed["context"]["facts"], {"insurance_months": 18})
        self.assertEqual(packed["context"]["pending_field"], "involuntary_job_loss")

    def test_to_interpretation_handles_set_unset_and_order(self):
        v1_result = {
            "status": "ok",
            "matter_candidates": ["FS-001"],
            "goal": "eligibility",
            "subject_id": "self",
            "fact_updates": [
                FactUpdate("unemployment_registered", "set", False, False, "没登记").to_dict(),
                FactUpdate("unemployment_registered", "set", True, True, "后来办了").to_dict(),
                FactUpdate("insurance_months", "unset", None, True, "记错了先不算").to_dict(),
            ],
            "rewritten_query": "失业保险金申领 受理条件",
            "ambiguities": [],
            "cannot_confirm": False,
        }
        parsed = to_interpretation(v1_result, default_query="原话")
        self.assertEqual(parsed.candidates, ("FS-001",))
        self.assertEqual(parsed.goal, "eligibility")
        self.assertEqual(parsed.query, "失业保险金申领 受理条件")
        self.assertTrue(parsed.facts["unemployment_registered"])
        self.assertIn("insurance_months", parsed.facts)
        self.assertIsNone(parsed.facts["insurance_months"])
        self.assertNotIn("seeking_work", parsed.facts)

    def test_to_interpretation_rejects_corrupt_fact_values(self):
        bad_bool = {
            "status": "ok",
            "matter_candidates": ["FS-001"],
            "fact_updates": [{"field": "seeking_work", "op": "set", "value": "unknown"}],
        }
        with self.assertRaises(ValueError):
            to_interpretation(bad_bool)

        bad_int = {
            "status": "ok",
            "matter_candidates": ["FS-001"],
            "fact_updates": [{"field": "insurance_months", "op": "set", "value": True}],
        }
        with self.assertRaises(ValueError):
            to_interpretation(bad_int)

        bad_op = {
            "status": "ok",
            "matter_candidates": ["FS-001"],
            "fact_updates": [{"field": "seeking_work", "op": "delete", "value": None}],
        }
        with self.assertRaises(ValueError):
            to_interpretation(bad_op)

    def test_to_interpretation_falls_back_to_default_query(self):
        parsed = to_interpretation({"status": "no_match", "rewritten_query": ""}, "原始问句")
        self.assertEqual(parsed.candidates, ())
        self.assertEqual(parsed.query, "原始问句")


class TestCitizenQueryDataset(unittest.TestCase):
    def test_dataset_schema_coverage_and_edge_cases(self):
        self.assertTrue(DATASET_PATH.exists(), f"缺少题库文件：{DATASET_PATH}")
        rows = load_query_dataset(DATASET_PATH)
        self.assertGreaterEqual(len(rows), 60)

        seen_ids: set[str] = set()
        single_turn_counts: Counter[str] = Counter()
        splits: Counter[str] = Counter()
        categories: set[str] = set()

        for row in rows:
            qid = row["id"]
            self.assertNotIn(qid, seen_ids, f"重复题目 ID：{qid}")
            seen_ids.add(qid)
            self.assertIn(row["split"], ("dev", "eval"))
            splits[row["split"]] += 1
            categories.add(row["category"])
            self.assertIsInstance(row["text"], str)
            self.assertTrue(row["text"].strip())

            matters = row["expected_matters"]
            self.assertTrue(matters)
            for matter in matters:
                self.assertIn(matter, MATTER_TITLES, f"{qid} 含非法事项：{matter}")
            if row["category"] == "single_turn":
                self.assertEqual(len(matters), 1)
                single_turn_counts[matters[0]] += 1

            goal = row["expected_goal"]
            if goal is not None:
                self.assertIn(goal, VALID_GOALS, f"{qid} 含非法目标：{goal}")

            for field, value in row["expected_facts"].items():
                if field in BOOL_FACT_FIELDS:
                    self.assertIs(type(value), bool, f"{qid} 布尔字段类型错：{field}={value!r}")
                elif field in NON_NEGATIVE_INT_FIELDS:
                    self.assertIs(type(value), int)
                    self.assertGreaterEqual(value, 0)

        for matter_id in MATTER_TITLES:
            self.assertGreaterEqual(
                single_turn_counts[matter_id], 5, f"{matter_id} 单轮问法不足 5 条"
            )
        self.assertGreater(splits["dev"], 0)
        self.assertGreater(splits["eval"], 0)
        self.assertTrue(
            {
                "ambiguity",
                "short_answer",
                "correction",
                "unset",
                "unknown",
                "actor_vs_subject",
                "switch",
            }.issubset(categories)
        )


class TestPlanARuleInterpreter(unittest.TestCase):
    def test_all_72_citizen_queries_pass_full_nlu_contract(self):
        rows = load_query_dataset(DATASET_PATH)
        report = evaluate_nlu(rows, interpret_turn_v1)
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["matter_exact"], len(rows))
        self.assertEqual(report["goal_exact"], len(rows))
        self.assertEqual(report["subject_exact"], len(rows))
        self.assertEqual(report["facts_exact"], len(rows))
        self.assertEqual(report["unset_exact"], len(rows))
        self.assertEqual(report["cannot_confirm_exact"], len(rows))

    def test_context_guards_and_order_independence(self):
        fs001_ctx = {"matter_id": "FS-001", "goal": "materials", "facts": {}}
        candidates, _, _ = detect_matters(
            "还有个事，我社保卡丢了，正在补办。身份证和我自己的银行卡都在，该怎么带？",
            fs001_ctx,
        )
        self.assertEqual(candidates, ("FS-001",))
        self.assertEqual(
            detect_goal(
                "还有个事，我社保卡丢了，正在补办。身份证和我自己的银行卡都在，该怎么带？",
                "FS-001",
                fs001_ctx,
            ),
            "payment",
        )

        fs002_ctx = {
            "matter_id": "FS-002",
            "pending_field": "planned_registration_in_guangdong",
        }
        self.assertEqual(detect_matters("三水落户。要带什么？", fs002_ctx)[0], ("FS-002",))
        self.assertEqual(detect_matters("办护照要什么材料？", None)[0], ("other",))
        self.assertEqual(detect_matters("大陆居民居住证怎么续签？", None)[0], ("other",))
        self.assertEqual(detect_matters("今天天气真好", None)[0], ())
        self.assertEqual(detect_matters("第一次办", None)[0], ())
        self.assertEqual(detect_subject("我帮我妈打听一下，她被裁员了能领失业金吗？"), "mother")

        # 语序反转鲁棒性：无论先说“我是孩子妈妈”还是先说“让我姐姐代领”，办理人都是 delegate
        for sentence in (
            "我是孩子妈妈，第一次办出生证明，让我姐姐代领。",
            "让我姐姐代领，我是孩子妈妈，第一次办出生证明。",
        ):
            parsed = interpret_turn_for_workflow(sentence, None)
            self.assertEqual(parsed.candidates, ("FS-002",))
            self.assertEqual(parsed.facts.get("application_actor"), "delegate")

    def test_unset_correction_unknown_and_rewrite_contracts(self):
        ctx = {
            "matter_id": "FS-001",
            "subject_id": "self",
            "goal": "eligibility",
            "facts": {"insurance_months": 18, "insurance_year_met": True},
            "pending_field": None,
        }
        corrected = interpret_turn_v1({
            "api_version": "1",
            "text": "更正一下，我累计只交了十个月。",
            "context": ctx,
        })
        self.assertEqual(corrected["status"], "ok")
        self.assertTrue(all(u["is_correction"] for u in corrected["fact_updates"]))
        self.assertIn("累计缴费10个月", corrected["rewritten_query"])
        self.assertIn("缴费不满一年", corrected["rewritten_query"])
        # 绝不修改入参 context
        self.assertEqual(ctx["facts"]["insurance_months"], 18)

        withdrawn = interpret_turn_v1({
            "api_version": "1",
            "text": "刚才说错了，先不算我代办。",
            "context": {
                "matter_id": "FS-001",
                "facts": {"application_actor": "delegate"},
            },
        })
        self.assertEqual(
            [(u["field"], u["op"], u["value"]) for u in withdrawn["fact_updates"]],
            [("application_actor", "unset", None)],
        )
        adapted = to_interpretation(withdrawn)
        self.assertIn("application_actor", adapted.facts)
        self.assertIsNone(adapted.facts["application_actor"])

        uncertain = interpret_turn_v1({
            "api_version": "1",
            "text": "以前领过，但不记得有没有领完。",
            "context": {
                "matter_id": "FS-001",
                "pending_field": "has_remaining_benefit_period",
            },
        })
        self.assertEqual(uncertain["fact_updates"], [])
        self.assertTrue(uncertain["cannot_confirm"])
        self.assertTrue(uncertain["ambiguities"])

        # 无关输入返回 no_match，不静默归类到 FS-001
        no_match = interpret_turn_v1({"api_version": "1", "text": "今天天气怎么样"})
        self.assertEqual(no_match["status"], "no_match")
        self.assertEqual(no_match["matter_candidates"], [])


class TestPlanBLLMInterpreter(unittest.TestCase):
    def test_parse_llm_payload_validates_and_sanitizes_hallucinations(self):
        # 模拟模型返回 markdown 代码块 + 合法字段 + 非法 goal + 布尔字段塞 "unknown"
        raw = """```json
        {
          "matter_candidates": ["FS-001", "FS-999"],
          "goal": "hallucinated_goal",
          "subject_id": "mother",
          "fact_updates": [
            {"field": "insurance_months", "op": "set", "value": 10, "is_correction": true, "quote": "只交了十个月"},
            {"field": "has_remaining_benefit_period", "op": "set", "value": "unknown", "quote": "不记得"},
            {"field": "application_actor", "op": "unset", "value": "delegate", "quote": "先不算代办"}
          ],
          "rewritten_query": "失业保险金申领 受理条件 累计缴费10个月",
          "ambiguities": [],
          "cannot_confirm": false
        }
        ```"""
        parsed = parse_llm_payload(raw, "我只交了十个月，不记得有没有领完，先不算代办。")
        self.assertEqual(parsed["status"], "ok")
        self.assertEqual(parsed["matter_candidates"], ["FS-001"])
        self.assertIsNone(parsed["goal"])
        self.assertTrue(parsed["cannot_confirm"])
        # "unknown" 被拦截转为 cannot_confirm，unset 的 value 被强制归零为 None
        self.assertEqual(
            [(u["field"], u["op"], u["value"]) for u in parsed["fact_updates"]],
            [
                ("insurance_months", "set", 10),
                ("application_actor", "unset", None),
            ],
        )
        self.assertGreaterEqual(len(parsed["ambiguities"]), 3)

    def test_rejects_ungrounded_facts_and_unknown_enums(self):
        payload = {"matter_candidates": ["FS-001"], "fact_updates": [
            {"field": "involuntary_job_loss", "op": "set", "value": False, "quote": "我主动辞职"},
        ]}
        with self.assertRaisesRegex(ValueError, "用户原话"):
            parse_llm_payload(json.dumps(payload), "失业保险金能领吗？")
        payload["fact_updates"] = [
            {"field": "application_actor", "op": "set", "value": "made_up", "quote": "本人办理"},
        ]
        with self.assertRaisesRegex(ValueError, "非法事实枚举"):
            parse_llm_payload(json.dumps(payload), "我本人办理。")

    def test_llm_interpreter_success_and_error_handling(self):
        req = {"api_version": "1", "text": "我妈的社保卡丢了能补办吗？", "context": None}

        # 未配置模型时返回标准 error，不崩溃
        with patch.dict("os.environ", {"GOVANSWER_MODEL": ""}):
            missing = interpret_turn_llm_v1(req, model="")
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["error"]["code"], "missing_model")

        # 模拟正常 Chat Completions JSON 响应
        fake_llm_reply = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "matter_candidates": ["FS-003"],
                        "goal": "eligibility",
                        "subject_id": "mother",
                        "fact_updates": [
                            {"field": "card_reason", "op": "set", "value": "lost", "quote": "社保卡丢了"}
                        ],
                        "rewritten_query": "社会保障卡补领、换领、换发 丢失补领 受理条件",
                        "ambiguities": [],
                        "cannot_confirm": False,
                    }, ensure_ascii=False)
                }
            }]
        }
        ok = interpret_turn_llm_v1(
            req,
            model="demo-model",
            base_url="https://example.invalid/v1",
            api_key="",
            opener=lambda _r, timeout=30: _FakeHTTPResponse(fake_llm_reply),
        )
        self.assertEqual(ok["status"], "ok")
        self.assertEqual(ok["matter_candidates"], ["FS-003"])
        self.assertEqual(ok["subject_id"], "mother")

        # 模拟网络错误 -> retryable=True
        def _raise_url_error(_r, timeout=30):
            raise URLError("connection refused")

        net_err = interpret_turn_llm_v1(
            req, model="demo-model", opener=_raise_url_error
        )
        self.assertEqual(net_err["status"], "error")
        self.assertEqual(net_err["error"]["code"], "llm_network_error")
        self.assertTrue(net_err["error"]["retryable"])

        # 模拟 HTTP 400 -> retryable=False
        def _raise_http_400(_r, timeout=30):
            raise HTTPError(
                "https://example.invalid", 400, "Bad Request", {}, io.BytesIO(b"")
            )

        http_err = interpret_turn_llm_v1(
            req, model="demo-model", opener=_raise_http_400
        )
        self.assertEqual(http_err["status"], "error")
        self.assertFalse(http_err["error"]["retryable"])

        # 混合模式在模型失败时自动降级到方案 A
        hybrid = interpret_turn_hybrid_v1(
            req, model="demo-model", opener=_raise_url_error
        )
        self.assertEqual(hybrid["status"], "ok")
        self.assertEqual(hybrid["matter_candidates"], ["FS-003"])
        self.assertEqual(hybrid["fallback_from"], "llm")

        # Workflow 适配器同样可优雅降级
        wf_interp = interpret_turn_llm_for_workflow(
            "我妈的社保卡丢了能补办吗？",
            None,
            model="demo-model",
            fallback_to_rule=True,
            opener=_raise_url_error,
        )
        self.assertEqual(wf_interp.candidates, ("FS-003",))


class TestRetrievalEvaluation(unittest.TestCase):
    def test_dirty_template_filter_removes_unrelated_archive_text(self):
        raw_docs = load_documents(str(DEFAULT_GUIDES_PATH))
        dirty_before = [doc.id for doc in raw_docs if "未开放档案" in doc.text]
        self.assertGreaterEqual(len(dirty_before), 10)

        cleaned_docs = [strip_dirty_process_templates(doc) for doc in raw_docs]
        dirty_after = [doc.id for doc in cleaned_docs if "未开放档案" in doc.text]
        self.assertEqual(dirty_after, [])
        # 保留受理条件和申请材料不丢失
        for raw, cleaned in zip(raw_docs, cleaned_docs):
            self.assertIn("## 受理条件", cleaned.text)
            self.assertIn("## 申请材料", cleaned.text)
            self.assertEqual(raw.id, cleaned.id)

    def test_rewriting_improves_single_and_multi_turn_bm25_retrieval(self):
        report = evaluate_retrieval(filter_dirty=True)
        self.assertGreater(
            report["single_turn_rewritten"]["hit1"],
            report["single_turn_raw"]["hit1"],
        )
        self.assertEqual(report["single_turn_rewritten"]["hit3"], 1.0)
        self.assertEqual(report["multi_turn_rewritten"]["hit1"], 1.0)
        self.assertEqual(report["degraded"], [])
        # Q-006（FS-002 vs FS-007 经典 BM25 陷阱）被改写成功从第 2 救回第 1
        improved_ids = {item["id"] for item in report["improved"]}
        self.assertIn("Q-006", improved_ids)


if __name__ == "__main__":
    unittest.main()
