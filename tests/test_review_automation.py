"""Exercise the review publisher without GitHub credentials or model weights."""

import io
import zipfile
import os
import runpy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "review.py"


class ReviewAutomation(unittest.TestCase):
    def setUp(self):
        self.script = runpy.run_path(str(SCRIPT))
        self.pr = {
            "state": "open",
            "head": {"sha": "abc"},
            "base": {"ref": "main"},
            "draft": False,
            "changed_files": 1,
        }
        self.files = [
            [{"filename": "src/example.py", "status": "modified", "patch": "+x"}]
        ]

    def publish(self, api):
        main = self.script["main"]
        env = {"GH_REPO": "test/repo", "PR": "7", "HEAD_SHA": "abc"}
        with (
            patch.dict(os.environ, env),
            patch.dict(main.__globals__, api=api, report_for=lambda _: "</pre>@user"),
        ):
            main("publish")

    def test_comment_only_and_escape_model_output(self):
        api = Mock(side_effect=[self.pr, {}])
        self.publish(api)
        body = api.call_args.kwargs["body"]
        self.assertEqual(body["event"], "COMMENT")
        self.assertEqual(body["commit_id"], "abc")
        self.assertIn("&lt;/pre&gt;＠user", body["body"])

    def test_new_commit_prevents_stale_comment(self):
        updated = dict(self.pr, head={"sha": "def"})
        api = Mock(side_effect=[updated])
        with self.assertRaises(RuntimeError):
            self.publish(api)
        self.assertEqual(api.call_count, 1)

    def test_report_partial_coverage(self):
        files = [{"filename": "data.bin"}, dict(self.files[0][0], patch="+" * 40000)]
        chunks, omitted = self.script["prepare"](files)
        self.assertEqual(len(chunks), 3)
        self.assertCountEqual(omitted, ["data.bin", "src/example.py"])

    def test_accept_only_one_bounded_text_file(self):
        for filename, text in [
            ("review.txt", "已复核"),
            ("../data", "x"),
            ("review.txt", "x" * 50001),
        ]:
            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as report:
                report.writestr(filename, text.encode())
            if filename == "review.txt" and len(text) < 50000:
                self.assertEqual(self.script["read_report"](archive.getvalue()), text)
            else:
                with self.assertRaises(ValueError):
                    self.script["read_report"](archive.getvalue())
