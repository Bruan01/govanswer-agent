"""Model-directed tool calls, persistence, authentication, and key isolation."""

import copy
from dataclasses import replace
from io import BytesIO
from http.client import HTTPConnection
from http.cookies import SimpleCookie
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
import uuid

from govanswer.app.agent import GovAgent
from govanswer.app.application import Application, RequestError
from govanswer.retrieval.knowledge import Index, load_documents
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.provider import DEFAULT_CONFIG, ProviderError, SiliconFlow, validate_config
from govanswer.app.react_agent import ReactAgent, decode_state
from govanswer.app.storage import Store
from govanswer.app.web import create_server
from govanswer.app.workflow import Session
from govanswer.retrieval.foshan import FoshanCorpus


class FakeProvider:
    """Deterministic remote protocol fixture, not a real model result."""
    def __init__(self):
        self.calls = 0

    def step(self, config, messages, tools):
        if not config["api_key"] or not config["model"]:
            raise ProviderError("请先配置 API Key 和模型。")
        self.calls += 1
        assert {tool["function"]["name"] for tool in tools} == {
            "list_services", "check_case", "search_foshan", "discover_services",
        }
        last = messages[-1]
        if last["role"] == "tool":
            observation = json.loads(last["content"])
            if "当前目录" in observation:
                reply = json.dumps({"intro": "我可以帮您查询。", "items": list(observation["当前目录"]["topics"])})
            elif "sources" in observation:
                reply = observation["sources"]["E1"]["原文"] + " [E1]"
            else:
                reply = "明白了。\n{{核验结果}}"
            return {"content": reply}, {"total_tokens": 10}
        text = last["content"]
        if text in ("您好！", "谢谢！", "你是谁？"):
            return {"content": {"您好！": "您好，您想办理什么事项？", "谢谢！": "不客气！",
                                "你是谁？": "我是 GovAnswer。"}[text]}, {"total_tokens": 10}
        name = "list_services" if text in {
            "我可以做什么？", "我能做什么？", "只有这两种吗？", "只有这三种吗？", "我在南海区",
        } else "check_case"
        return {"tool_calls": [
            {"id": name, "type": "function", "function": {"name": name, "arguments": "{}"}},
        ]}, {"total_tokens": 10}

    def models(self, config):
        if not config["api_key"]:
            raise ProviderError("尚未填写 API Key。")
        return ["test/chat-model"]

    def test(self, config):
        if not config["api_key"]:
            raise ProviderError("尚未填写 API Key。")
        return {"ok": True, "model": config["model"], "reply": "连接成功", "latency_ms": 1,
                "usage": {"total_tokens": 3}}


def configured():
    return {**DEFAULT_CONFIG, "api_key": "test-fixture-key", "model": "test/chat-model"}


class ReactTests(unittest.TestCase):
    def test_model_calls_registered_tools_and_events_match_actual_execution(self):
        provider = FakeProvider()
        events = []
        result = ReactAgent(create_pilot_workflow(), provider).run(
            Session(), "失业保险金能网上办吗？", configured(), lambda name, value: events.append((name, copy.deepcopy(value))),
        )
        self.assertEqual(result["generation"]["mode"], "react")
        self.assertEqual(result["generation"]["usage"]["total_tokens"], 20)
        self.assertEqual([row["tool"] for row in result["trace"]],
                         ["understand_question", "evaluate_case", "retrieve_evidence"])
        self.assertEqual([value["tool"] for name, value in events if name == "tool_start"],
                         [row["tool"] for row in result["trace"]])
        self.assertTrue(all(not row["placeholder"] and row["status"] == "completed" for row in result["trace"]))
        self.assertIn("网上办理", result["reply"])
        self.assertIn("[E1]", result["reply"])

    def test_job_loss_clarifies_without_inventing_a_fact_or_repeating(self):
        agent = ReactAgent(create_pilot_workflow(), FakeProvider())
        for config in (configured(), DEFAULT_CONFIG):
            def ask(previous, text):
                return agent.run(decode_state(previous["runtime_state"]) if previous else Session(), text, config)
            first = ask(None, "最近没工作了，能领失业保险金吗？")
            vague = ask(first, "正常结束的")
            self.assertNotIn("怎么结束", vague["reply"])
            self.assertIn("主动辞职", vague["reply"])
            self.assertNotIn("involuntary_job_loss", vague["case"]["facts"])
            self.assertEqual(vague["sources"][0]["lines"]["start"], 19)
            self.assertEqual(ask(vague, "正常结束的")["action"], "partial")
            expiry = ask(vague, "合同到期了")
            self.assertIn("不续签", expiry["reply"])
            self.assertFalse(expiry["case"]["facts"])
            for denied in ("不是公司不续签", "公司没有辞退我", "我没被公司辞退", "我没有被公司裁员"):
                self.assertNotIn("involuntary_job_loss", ask(vague, denied)["case"]["facts"])
            self.assertEqual(ask(vague, "第二种")["case"]["clarification"], "expiry")
            self.assertEqual(ask(vague, "合同到期，没续签")["case"]["clarification"], "expiry")
            self.assertEqual(ask(expiry, "公司")["case"]["pending"], "insurance_months")
            self.assertIs(ask(expiry, "我自己")["case"]["facts"]["involuntary_job_loss"], False)
            self.assertIs(ask(expiry, "第一种")["case"]["facts"]["involuntary_job_loss"], True)
            self.assertIs(ask(vague, "第一种")["case"]["facts"]["involuntary_job_loss"], False)
            self.assertEqual(ask(expiry, "不知道")["decision"]["reason"], "user_unknown")
            advanced = ask(expiry, "公司提出的")
            self.assertIs(advanced["case"]["facts"]["involuntary_job_loss"], True)
            self.assertEqual(advanced["case"]["pending"], "insurance_months")
            self.assertFalse(advanced["case"]["clarification"])
            self.assertIs(ask(vague, "自己提的")["case"]["facts"]["involuntary_job_loss"], False)
            self.assertNotIn("involuntary_job_loss", ask(vague, "不是我主动辞职")["case"]["facts"])
            self.assertIs(ask(advanced, "自己提的")["case"]["facts"]["involuntary_job_loss"], True)
            self.assertEqual(ask(vague, "你好")["action"], "answer")

    def test_social_turns_and_missing_matter_do_not_enter_business_tools(self):
        workflow = create_pilot_workflow()
        agent = ReactAgent(workflow, FakeProvider())
        for config in (configured(), DEFAULT_CONFIG):
            with self.subTest(react=bool(config["api_key"])):
                greeting = agent.run(Session(), "您好！", config)
                self.assertEqual(greeting["decision"]["reason"], "social")
                self.assertIn("您想办理什么事项", greeting["reply"])
                self.assertIsNone(greeting["case"])
                self.assertFalse(greeting["sources"])
                if config["api_key"]:
                    self.assertEqual([row["tool"] for row in greeting["trace"]], [])
                no_matter = agent.run(Session(), "我想咨询一下", config)
                self.assertEqual(no_matter["action"], "clarify_matter")
                request = agent.run(Session(), "你好，失业保险金能申请吗？", config)
                self.assertEqual(request["case"]["pending"], "involuntary_job_loss")
                state = decode_state(request["runtime_state"])
                thanks = agent.run(state, "谢谢！", config)
                self.assertIn("不客气", thanks["reply"])
                self.assertEqual(decode_state(thanks["runtime_state"]), state)
                unsupported = agent.run(Session(), "你好，护照怎么办？", config)
                self.assertEqual(unsupported["action"], "unsupported")

        self.assertEqual(workflow.handle_turn(Session(), "你好").decision.reason, "social")

    def test_capability_questions_use_the_loaded_service_catalog(self):
        workflow = create_pilot_workflow()
        with TemporaryDirectory() as directory:
            row = {"id": "card", "kind": "faq", "topic_ids": ["FS-003"], "region_code": "440607",
                   "region": "佛山市三水区", "url": "https://example.org/card", "usage": "reference",
                   "title": "社保卡补领", "text": "三水区社保卡补领参考资料。"}
            Path(directory, "faqs.jsonl").write_text(json.dumps(row), encoding="utf-8")
            agent = ReactAgent(workflow, FakeProvider(), FoshanCorpus(directory))
            for config in (configured(), DEFAULT_CONFIG):
                with self.subTest(react=bool(config["api_key"])):
                    first = agent.run(Session(), "我可以做什么？", config)
                    follow_up = agent.run(decode_state(first["runtime_state"]), "只有这三种吗？", config)
                    for result in (first, follow_up):
                        self.assertEqual(result["decision"]["reason"], "capabilities")
                        self.assertIn("失业保险金申领", result["reply"])
                        self.assertIn("社会保障卡补领", result["reply"])
                        self.assertNotIn("生育津贴", result["reply"])
                        self.assertEqual(result["sources"], [])
                        if config["api_key"]:
                            self.assertEqual([row["tool"] for row in result["trace"]], ["list_services"])

        vague = workflow.handle_turn(Session(), "我想咨询一下")
        self.assertEqual(vague.action, "clarify_matter")
        request = workflow.handle_turn(Session(), "你好，失业保险金怎么办？")
        self.assertEqual(request.case.matter, "FS-001")
        short = workflow.handle_turn(request.state, "只有这三种吗？")
        self.assertEqual(short.case.matter, "FS-001")
        self.assertEqual(short.decision.reason, "missing_facts")

    def test_district_given_before_a_matter_survives_scope_and_identity_questions(self):
        with TemporaryDirectory() as directory:
            source = {"kind": "faq", "region_code": "440605", "region": "佛山市南海区",
                      "url": "https://example.org/guide", "usage": "reference"}
            rows = [
                {**source, "id": "replacement", "topic_ids": ["FS-007"],
                 "title": "南海出生医学证明补发", "text": "南海区出生医学证明补发材料。"},
                {**source, "id": "another-district", "topic_ids": ["FS-009"],
                 "region_code": "440606", "region": "佛山市顺德区",
                 "title": "顺德生育津贴", "text": "顺德区生育津贴资料。"},
            ]
            Path(directory, "faqs.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in rows),
                encoding="utf-8",
            )
            agent = ReactAgent(create_pilot_workflow(), FakeProvider(), FoshanCorpus(directory))
            for config in (configured(), DEFAULT_CONFIG):
                with self.subTest(react=bool(config["api_key"])):
                    state = Session()
                    for message, reason in (
                        ("我能做什么？", "capabilities"),
                        ("我在南海区", "capabilities"),
                        ("只有这两种吗？", "capabilities"),
                        ("你是谁？", "identity"),
                        ("出生证明丢了怎么补发？", "guide_reference"),
                    ):
                        result = agent.run(state, message, config)
                        state = decode_state(result["runtime_state"])
                        self.assertEqual(result["decision"]["reason"], reason)
                        if message != "我能做什么？":
                            self.assertEqual(state.preferred_region, "440605")
                        if message in ("我在南海区", "只有这两种吗？"):
                            self.assertIn("南海区", result["reply"])
                            self.assertIn("出生医学证明》补发", result["reply"])
                            self.assertNotIn("三水区", result["reply"])
                            self.assertNotIn("顺德生育津贴", result["reply"])
                    self.assertEqual([hit["region"] for hit in result["sources"]], ["佛山市南海区"])
                    new_chat = agent.run(Session(), "出生证明丢了怎么补发？", config)
                    self.assertEqual(new_chat["decision"]["reason"], "region_unclear")

    def test_missing_credentials_fall_back_without_a_network_request(self):
        with patch("govanswer.app.provider.build_opener") as opener:
            result = ReactAgent(create_pilot_workflow(), SiliconFlow()).run(
                Session(), "失业保险金能网上办吗？", DEFAULT_CONFIG,
            )
        opener.assert_not_called()
        self.assertEqual(result["generation"]["mode"], "fallback")
        self.assertEqual(result["trace"], [])

    def test_model_text_cannot_replace_supported_answer_or_question(self):
        class IncorrectProvider(FakeProvider):
            def step(self, config, messages, tools):
                message, usage = super().step(config, messages, tools)
                message["content"] = "只接受窗口办理。[E1]"
                return message, usage

        agent = ReactAgent(create_pilot_workflow(), IncorrectProvider())
        result = agent.run(Session(), "失业保险金能网上办吗？", configured())
        self.assertEqual(result["generation"]["mode"], "react")
        self.assertIn("包括网上办理、窗口办理和快递申请", result["reply"])
        self.assertIn("[E1]", result["reply"])
        self.assertNotIn("只接受窗口办理", result["reply"])

        result = agent.run(Session(), "最近没工作了，能领失业保险金吗？", configured())
        self.assertEqual(result["action"], "clarify")
        self.assertEqual(result["generation"]["mode"], "react")
        self.assertIn("您之前的工作是怎么结束的？", result["reply"])
        self.assertNotIn("只接受窗口办理", result["reply"])

    def test_wrong_version_hides_the_authorization_gap_in_both_modes(self):
        workflow = create_pilot_workflow()
        fetch = workflow.retrieve_evidence

        def retrieve(*args):
            return tuple(replace(hit, version="12") if hit.lines.start == 53 else hit for hit in fetch(*args))

        workflow.retrieve_evidence = retrieve
        agent = ReactAgent(workflow, FakeProvider())
        for config in (DEFAULT_CONFIG, configured()):
            with self.subTest(react=bool(config["api_key"])):
                prepared = agent.run(
                    Session(), "孩子是在三水有助产资质的医院出生。我是孩子爸爸，想第一次办出生证明，需要验亲子关系吗？",
                    config,
                )
                result = agent.run(
                    decode_state(prepared["runtime_state"]), "医院没法核实孩子母亲的信息，我也拿不到她的委托书。",
                    config,
                )
                self.assertEqual(result["decision"]["reason"], "missing_evidence")
                self.assertEqual(result["action"], "partial")
                self.assertIn("父子亲子鉴定证明", result["reply"])
                self.assertNotIn("替代材料", result["reply"])
                self.assertEqual(result["decision"]["missing_references"][0], {"start": 53, "end": 57})
                self.assertTrue(all(hit["version"] == "13" for hit in result["sources"]))

    def test_foshan_lookup_uses_confirmed_district_and_reference_records(self):
        with TemporaryDirectory() as directory:
            base = {"kind": "faq", "topic_ids": ["FS-007"], "region_code": "440605",
                    "region": "佛山市南海区", "url": "https://example.org/fs007",
                    "title": "出生医学证明遗失补发材料", "usage": "reference"}
            rows = [
                {**base, "id": "current", "text": "出生医学证明补发需提交书面申请。"},
                {**base, "id": "different_district", "region_code": "440607", "region": "佛山市三水区",
                 "text": "本段仅用于三水区补发。"},
                {**base, "id": "expired", "usage": "hold", "text": "已暂停使用的补发资料。"},
                {**base, "id": "dated", "usage": "event_specific", "text": "仅适用特定日期的补发资料。"},
                {**base, "id": "first_issue", "topic_ids": ["FS-002"], "text": "出生医学证明首次签发资料。"},
                {**base, "id": "benefit_faq", "topic_ids": ["FS-001"], "region_code": "440607",
                 "region": "佛山市三水区", "title": "领取失业保险金期间的医保",
                 "text": "失业保险金领取期间医保缴费的官方参考资料。"},
            ]
            Path(directory, "faqs.jsonl").write_text(
                "\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8",
            )
            corpus = FoshanCorpus(directory)
            agent = ReactAgent(create_pilot_workflow(), FakeProvider(), corpus)
            self.assertEqual(corpus.record_count, 4)
            for config in (DEFAULT_CONFIG, configured()):
                with self.subTest(react=bool(config["api_key"])):
                    question = agent.run(Session(), "出生证明丢了怎么补发？", config)
                    self.assertEqual(question["decision"]["reason"], "region_unclear")
                    self.assertFalse(question["sources"])
                    result = agent.run(decode_state(question["runtime_state"]), "南海区。", config)
                    self.assertEqual(result["decision"]["reason"], "guide_reference")
                    self.assertIn("书面申请", result["reply"])
                    self.assertEqual([r["source_id"] for r in result["sources"]], ["current"])
                    self.assertEqual(result["sources"][0]["matter"], "FS-007")
                    if config["api_key"]:
                        self.assertEqual(result["generation"]["mode"], "react")
                        self.assertEqual([item["tool"] for item in result["trace"]],
                                         ["understand_question", "search_foshan"])

            faq = agent.run(Session(), "三水领取失业保险金期间还需要交医保吗？", configured())
            self.assertEqual(faq["decision"]["reason"], "guide_reference")
            self.assertEqual(faq["sources"][0]["source_id"], "benefit_faq")
            pilot = agent.run(Session(), "我在三水，公司裁员了，能领失业保险金吗？", configured())
            self.assertEqual(pilot["case"]["pending"], "insurance_months")
            self.assertEqual(pilot["trace"][1]["tool"], "evaluate_case")

    def test_model_stopping_before_business_tools_uses_local_fallback(self):
        class StopsEarly(FakeProvider):
            def step(self, config, messages, tools):
                return {"content": "请到窗口办理。", "tool_calls": []}, {}

        result = ReactAgent(create_pilot_workflow(), StopsEarly()).run(
            Session(), "失业保险金能网上办吗？", configured(),
        )
        self.assertEqual(result["generation"]["mode"], "fallback")
        self.assertEqual(result["action"], "answer")
        self.assertTrue(result["sources"])
        self.assertEqual(result["trace"], [])

    def test_tool_budget_failure_falls_back_without_fabricated_success(self):
        class LoopProvider(FakeProvider):
            def step(self, config, messages, tools):
                return {"content": None, "tool_calls": [{"id": "loop", "type": "function",
                        "function": {"name": "unregistered", "arguments": "{}"}}]}, {}
        result = ReactAgent(create_pilot_workflow(), LoopProvider()).run(
            Session(), "失业保险金能网上办吗？", {**configured(), "max_steps": 2},
        )
        self.assertEqual(result["generation"]["mode"], "fallback")
        self.assertEqual(len(result["trace"]), 2)
        self.assertTrue(all(row["status"] == "error" for row in result["trace"]))
        self.assertIn("网上办理", result["reply"])

    def test_case_correction_survives_persistence_and_retries_are_cached(self):
        provider = FakeProvider()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "records.sqlite3"
            store = Store(path)
            store.set_setting("model_api", {**configured(), "enabled": False})
            app = Application(store, create_pilot_workflow(), provider)
            conversation_id = str(uuid.uuid4())
            first = "公司裁员了，已办失业登记，也在找工作，累计交了十八个月，能领失业保险金吗？"
            result = app.chat("owner-a", conversation_id, [first])
            self.assertEqual(result["action"], "answer")
            self.assertEqual(result["generation"]["mode"], "react")
            count = provider.calls
            self.assertTrue(app.chat("owner-a", conversation_id, [first])["cached"])
            self.assertEqual(provider.calls, count)
            store.close()
            store = Store(path)
            app = Application(store, create_pilot_workflow(), provider)
            correction = app.chat("owner-a", conversation_id, [first, "更正一下，只交了十个月。"])
            self.assertEqual(correction["generation"]["mode"], "react")
            self.assertEqual(correction["case"]["facts"]["insurance_months"], 10)
            self.assertEqual(correction["case"]["pending"], "has_remaining_benefit_period")
            with self.assertRaises(RequestError):
                app.chat("owner-b", conversation_id, [first])
            self.assertEqual(store.list_conversations(owner="owner-b")["total"], 0)
            self.assertEqual(store.stats()["turns"], 2)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            store.close()

    def test_config_rejects_key_redirects(self):
        with self.assertRaises(ValueError):
            validate_config({"base_url": "https://example.org/v1", "api_key": "fixture-key"}, DEFAULT_CONFIG)


class ProviderProtocolTests(unittest.TestCase):
    def test_actual_transport_uses_bearer_and_tools_without_returning_reasoning(self):
        response = {
            "choices": [{"message": {"content": None, "reasoning_content": "private fixture text",
                         "tool_calls": [{"id": "c1", "type": "function", "function": {
                             "name": "understand_question", "arguments": "{}"}}]}}],
            "usage": {"total_tokens": 12},
        }
        with patch("govanswer.app.provider.build_opener") as opener:
            opener.return_value.open.return_value.__enter__.return_value = BytesIO(json.dumps(response).encode())
            message, usage = SiliconFlow().step(configured(), [{"role": "user", "content": "测试"}], [])
            request = opener.return_value.open.call_args[0][0]
            self.assertEqual(request.full_url, "https://api.siliconflow.cn/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-fixture-key")
            payload = json.loads(request.data)
            self.assertEqual(payload["tool_choice"], "auto")
            self.assertIn("tools", payload)
            self.assertNotIn("reasoning_content", message)
            self.assertNotIn("private fixture text", json.dumps(message))
            self.assertEqual(usage["total_tokens"], 12)


class AdminHTTPTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.start_server(directory.name)

    def start_server(self, data_dir, corpus=None):
        self.data_dir = data_dir
        self.server = create_server(GovAgent(Index(load_documents())), port=0, provider=FakeProvider(),
                                    data_dir=data_dir, corpus=corpus)
        self.thread = Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookies = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, data=None, client=None):
        cookies = self.cookies if client is None else client
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            body = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
            connection.request(method, path, body, {"Content-Type": "application/json",
                               "Cookie": "; ".join(key + "=" + value for key, value in cookies.items())})
            response = connection.getresponse()
            for key, value in response.getheaders():
                if key.lower() == "set-cookie":
                    parsed = SimpleCookie()
                    parsed.load(value)
                    cookies.update({name: morsel.value for name, morsel in parsed.items()})
            raw = response.read()
            return response.status, raw
        finally:
            connection.close()

    def setup_admin(self):
        status, _ = self.request("POST", "/api/admin/setup", {"password": "test-password-123"})
        self.assertEqual(status, 200)

    def test_knowledge_is_admin_only_and_paged(self):
        root = "/api/admin/knowledge/"
        for route in ("kg", "kg/node?id=M-FS-001", "rag", "rag/source", "rag/stats"):
            self.assertEqual(self.request("GET", root + route)[0], 401)
        self.setup_admin()
        status, payload = self.request("GET", root + "kg?kind=Matter&limit=2")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(payload)["items"]), 2)
        self.assertEqual(self.request("GET", root + "kg/node?id=unknown")[0], 404)
        for query in ("page=0", "limit=51", "kind=invalid", "q=%00", "limit=-1"):
            self.assertEqual(self.request("GET", root + "kg?" + query)[0], 400)
        self.assertEqual(self.request("GET", root + "rag/stats")[0], 503)
        self.assertEqual(self.request("GET", root + "unknown")[0], 404)

    def test_login_settings_key_redaction_and_admin_only_records(self):
        self.assertEqual(self.request("GET", "/api/admin/settings")[0], 401)
        self.setup_admin()
        config = {**configured()}
        self.assertEqual(self.request("POST", "/api/admin/settings", config)[0], 200)
        status, body = self.request("GET", "/api/admin/settings")
        self.assertEqual(status, 200)
        self.assertNotIn(b"test-fixture-key", body)
        self.assertTrue(json.loads(body)["config"]["key_configured"])
        cid = str(uuid.uuid4())
        status, body = self.request("POST", "/api/chat", {"conversation_id": cid, "messages": ["失业保险金能网上办吗？"]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["generation"]["mode"], "react")
        self.assertEqual(self.request("GET", "/api/admin/conversations", client={})[0], 401)
        status, body = self.request("GET", "/api/admin/conversations?q=%E5%A4%B1%E4%B8%9A")
        self.assertEqual(json.loads(body)["total"], 1)
        status, body = self.request("GET", "/api/admin/conversations/" + cid)
        self.assertEqual(len(json.loads(body)["turns"][0]["result"]["trace"]), 3)
        status, _ = self.request("DELETE", "/api/conversations/" + cid)
        self.assertEqual(status, 200)
        status, body = self.request("GET", "/api/admin/conversations?status=deleted")
        self.assertEqual(json.loads(body)["total"], 1)
        self.assertEqual(json.loads(self.request("GET", "/api/conversations")[1])["conversations"], [])
        self.request("POST", "/api/admin/logout", {})
        self.assertEqual(self.request("GET", "/api/admin/settings")[0], 401)
        self.assertEqual(self.request("POST", "/api/admin/login", {"password": "wrong-password"})[0], 400)
        self.assertEqual(self.request("POST", "/api/admin/login", {"password": "test-password-123"})[0], 200)

    def test_saved_key_is_reused_after_server_restart(self):
        self.setup_admin()
        self.assertEqual(self.request("POST", "/api/admin/settings", configured())[0], 200)
        self.tearDown()
        self.start_server(self.data_dir)
        self.assertEqual(self.request("POST", "/api/admin/login", {"password": "test-password-123"})[0], 200)
        status, body = self.request("POST", "/api/admin/settings", {"api_key": "", "temperature": 0.1})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["config"]["key_configured"])
        self.assertNotIn(b"test-fixture-key", body)
        status, body = self.request("POST", "/api/chat", {"messages": ["失业保险金能网上办吗？"]})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["generation"]["mode"], "react")
        status, body = self.request("POST", "/api/admin/settings", {"clear_key": True})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)["config"]["key_configured"])

    def test_sse_reports_executed_tools_and_returns_final_result(self):
        self.setup_admin()
        self.request("POST", "/api/admin/settings", configured())
        status, body = self.request("POST", "/api/chat", {"conversation_id": str(uuid.uuid4()),
                                   "messages": ["失业保险金能网上办吗？"], "stream": True})
        self.assertEqual(status, 200)
        text = body.decode()
        self.assertEqual(text.count("event: tool_start"), 3)
        self.assertEqual(text.count("event: tool_end"), 3)
        self.assertIn("event: result", text)
        self.assertNotIn("test-fixture-key", text)
        self.assertNotIn("reasoning_content", text)

    def test_incremental_chat_supports_100_turns_and_rejects_stale_writes(self):
        cid = str(uuid.uuid4())
        for turn in range(1, 101):
            request = {"conversation_id": cid, "turn": turn, "message": f"第{turn}轮" + "字" * 990}
            status, _ = self.request("POST", "/api/chat", request)
            self.assertEqual(status, 200, turn)
        status, body = self.request("POST", "/api/chat", request)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["cached"])
        status, body = self.request("POST", "/api/chat", {**request, "message": "另一个标签页的问题", "stream": True})
        self.assertEqual(status, 200)
        self.assertIn('"status": 409', body.decode())
        self.assertEqual(self.request("POST", "/api/chat", {**request, "turn": 101})[0], 400)
        status, body = self.request("GET", "/api/conversations/" + cid)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["messages"]), 200)
        self.assertEqual(self.request("GET", "/api/conversations/" + cid, client={})[0], 404)

    def test_import_accepts_completed_legacy_history_larger_than_chat_limit(self):
        cid = str(uuid.uuid4())
        records = [
            message
            for turn in range(5)
            for message in (
                {"role": "user", "text": f"旧问题 {turn}"},
                {"role": "assistant", "text": "旧" * 10000},
            )
        ]
        status, body = self.request("POST", "/api/conversations/import", {"id": cid, "messages": records})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["imported"])
        status, body = self.request("GET", "/api/conversations/" + cid)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["messages"][-1]["text"], records[-1]["text"])


if __name__ == "__main__":
    unittest.main()
