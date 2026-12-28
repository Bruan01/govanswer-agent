"""Exercise the actual HTTP adapter and isolated multi-turn conversations."""

from http.client import HTTPConnection
import json
from threading import Thread
import unittest

from govanswer.app.agent import GovAgent
from govanswer.retrieval.knowledge import Index, load_documents
from govanswer.app.pilot import create_pilot_workflow
from govanswer.app.web import answer_chat, create_server


class ChatReplayTests(unittest.TestCase):
    def test_two_histories_preserve_corrections_and_do_not_share_facts(self):
        workflow = create_pilot_workflow()
        messages = [
            "公司裁员了，已办失业登记，也在找工作，累计交了十八个月，能领失业保险金吗？",
            "更正一下，只交了十个月。",
        ]
        corrected = answer_chat(workflow, messages)
        self.assertEqual(corrected["case"]["facts"]["insurance_months"], 10)
        self.assertEqual(corrected["case"]["pending"], "has_remaining_benefit_period")
        independent = answer_chat(workflow, ["最近没工作了，能领失业保险金吗？"])
        self.assertEqual(independent["case"]["facts"], {})
        self.assertEqual(independent["case"]["pending"], "involuntary_job_loss")
        self.assertTrue(corrected["sources"])

    def test_reject_invalid_or_oversized_history(self):
        workflow = create_pilot_workflow()
        for messages in (None, [], [""], [1], ["a" * 1001], ["你好"] * 101):
            with self.subTest(messages=str(messages)[:50]), self.assertRaises(ValueError):
                answer_chat(workflow, messages)


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        agent = GovAgent(Index(load_documents()))
        cls.server = create_server(agent, port=0)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def request(self, method, path, data=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            body = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
            conn.request(method, path, body, headers or {"Content-Type": "application/json"})
            response = conn.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            conn.close()

    def test_page_and_assets_are_served_from_package(self):
        for path, content_type, expected in (
            ("/", "text/html", "有什么可以帮你？"),
            ("/assets/app.js", "text/javascript", "/api/chat"),
            ("/assets/app.css", "text/css", ".sidebar"),
        ):
            with self.subTest(path=path):
                status, headers, body = self.request("GET", path)
                self.assertEqual(status, 200)
                self.assertIn(content_type, headers["Content-Type"])
                self.assertIn(expected, body.decode())
                self.assertEqual(headers["X-Content-Type-Options"], "nosniff")

    def test_chat_and_existing_ask_endpoints(self):
        status, _, body = self.request("POST", "/api/chat", {"messages": ["失业保险金能网上办吗？"]})
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["action"], "answer")
        self.assertEqual(data["decision"]["reason"], "ready")
        self.assertEqual(data["sources"][0]["matter"], "FS-001")
        status, _, body = self.request("POST", "/ask", {"question": "居住登记需要什么材料？"})
        self.assertEqual(status, 200)
        self.assertIn("answer", json.loads(body))

    def test_invalid_requests_cross_origin_and_path_traversal(self):
        self.assertEqual(self.request("POST", "/api/chat", {"messages": []})[0], 400)
        self.assertEqual(self.request("POST", "/api/chat", {}, {
            "Content-Type": "application/json", "Origin": "https://example.org",
        })[0], 403)
        self.assertEqual(self.request("POST", "/api/chat", {}, {
            "Content-Type": "text/plain",
        })[0], 415)
        self.assertEqual(self.request("GET", "/assets/../web.py")[0], 404)
        status, _, body = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"status": "ok"})


if __name__ == "__main__":
    unittest.main()
