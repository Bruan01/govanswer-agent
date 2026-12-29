"""Policy-only cache and per-conversation evaluation on fictional guides."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from govanswer.app.application import Application
from govanswer.app.eligibility import COMPILE, MATCH, evaluate, load_tree, validate
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.storage import Store
from govanswer.retrieval.foshan import FoshanCorpus
from test_react_admin import configured


A, B, C = "学历达到本科", "已取得培训证书", "在本区居住"
TEXT = f"1.{A}或{B}。2.{C}。"
TREE = {"all": [{"any": [A, B]}, C]}


class Model:
    def __init__(self):
        self.compiled = []
        self.facts = {}
        self.focus = ""

    def completion(self, config, messages):
        system = messages[0]["content"]
        data = json.loads(messages[1]["content"])
        if system == COMPILE:
            self.compiled.append(data)
            answer = TREE if C in data["条件原文"] else TREE["all"][0]
        elif system == MATCH:
            answer = self.facts
        elif "候选原文" in data:
            answer = {"ids": ["R1"]}
        else:
            answer = {"needs": ["人才安居补助"], "goal": "eligibility", "focus": self.focus,
                      "continuation": "continue" if data["待确认"] else "new"}
        return json.dumps(answer), {"total_tokens": 5}


class PolicyTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.store = Store(self.path / "test.db")
        self.addCleanup(self.store.close)
        self.store.set_setting("model_api", configured())
        self.model = Model()
        self.app = Application(self.store, create_pilot_workflow(), self.model, corpus=self.corpus())

    def corpus(self, version="1"):
        row = dict(id="g", title="人才安居补助", kind="guide", topic_ids=["NEW-X"],
                   region_code="440605", region="佛山市南海区", usage="reference", version=version,
                   text="受理条件\n" + TEXT, url="https://example.org/g")
        (self.path / "guides.jsonl").write_text(json.dumps(row), encoding="utf8")
        return FoshanCorpus(self.path)

    def chat(self, text="南海区人才安居补助我符合条件吗？", owner="a", prior=None):
        return self.app.chat(owner, prior["conversation_id"] if prior else None, [text], turn=2 if prior else 1)

    def test_cache_persists_and_answers_are_private(self):
        self.assertEqual(self.model.compiled, [])
        self.model.facts = {"E1.1": ["yes", "我是本科生"]}
        result = self.chat("我是本科生，南海区人才安居补助我符合条件吗？")
        self.assertEqual(result["eligibility"][0]["cache"], "miss")
        self.assertEqual(result["runtime_state"]["pending_condition"], C)
        self.assertNotIn("我是本科生", str(self.model.compiled))
        self.model.facts = {}
        other = Store(self.path / "test.db")
        self.addCleanup(other.close)
        self.app = Application(other, create_pilot_workflow(), self.model, corpus=self.corpus())
        second = self.chat(owner="b")
        self.assertEqual(second["eligibility"][0]["cache"], "hit")
        self.assertEqual(second["runtime_state"]["pending_condition"], A + "或" + B)
        self.assertNotIn("我是本科生", str(second))
        self.assertEqual(len(self.model.compiled), 1)
        self.app.runtime.corpus = self.corpus("2")
        self.assertEqual(self.chat()["eligibility"][0]["cache"], "miss")

    def test_continuation_and_unknown(self):
        first = self.chat()
        self.model.facts = {"E1.1": ["unknown", "不清楚"]}
        result = self.chat("不清楚", prior=first)
        self.assertEqual(result["eligibility"][0]["status"], "unknown")
        self.assertEqual(result["runtime_state"]["pending_condition"], B)
        self.assertEqual(len(self.model.compiled), 1)

    def test_vague_first_turn_is_not_an_answer(self):
        self.model.facts = {f"E1.{i}": ["unknown", "符合条件吗"] for i in range(1, 4)}
        self.model.focus = "人才安居补助"
        first = self.chat()
        self.assertEqual(first["runtime_state"]["pending_condition"], A + "或" + B)
        self.assertEqual(first["runtime_state"]["focus"], "")

    def test_partial_scope(self):
        self.model.focus = "学历"
        self.model.facts = {"E1.1": ["yes", "我是本科生"]}
        result = self.chat("我是本科生，只问学历，南海区人才安居补助我符合条件吗？")
        self.assertEqual(result["eligibility"][0]["scope"], "partial")
        self.assertNotIn(C, str(self.model.compiled))
        self.assertNotIn(C, result["reply"])
        self.assertEqual(result["action"], "answer")

    def test_answer_does_not_narrow_scope(self):
        first = self.chat()
        self.model.focus = "学历"
        self.model.facts = {"E1.1": ["yes", "学历达到本科"]}
        second = self.chat("学历达到本科", prior=first)
        self.assertEqual(second["runtime_state"]["pending_condition"], C)
        self.assertEqual(second["eligibility"][0]["cache"], "hit")

    def test_grounded_answers(self):
        self.model.facts = {"E1.1": ["yes", "用户没说过"]}
        result = self.chat()
        self.assertIn("eligibility_fallback", result)
        self.assertNotIn("eligibility", result)

    def test_short_circuit_and_validation(self):
        self.assertEqual(evaluate(TREE, {A: "yes"}), ("unknown", [C]))
        self.assertEqual(evaluate(TREE, {C: "no"}), ("no", []))
        self.assertEqual(evaluate(TREE, {B: "yes", C: "yes"}), ("yes", []))
        for bad in [None, {"code": [A, B]}, {"all": [A, C]}, {"any": ["虚构", C]}]:
            with self.assertRaises(ValueError):
                validate(bad, TEXT)

    def test_content_region_and_single_flight(self):
        src = {"matter": "N", "text": TEXT, "region": "A"}
        calls = []

        def fetch(source):
            def compile_policy(task, data):
                calls.append(data)
                return TREE
            return load_tree(self.store, source, "test", TEXT, compile_policy)[1]

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(fetch, [src] * 8))
        self.assertEqual(results.count("miss"), 1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(fetch(dict(src, region="B")), "miss")
        self.assertEqual(fetch(dict(src, text=TEXT + "新版本")), "miss")
