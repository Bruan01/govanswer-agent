"""Offline fixtures for the two public-source adapters."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from govanswer.collection import sources
from govanswer.collection.__main__ import collect, export, init, save
from govanswer.collection.records import links, make_article, pdf_sections
from govanswer.collection.sources import Client, classify


def family(code="BSS00000199", title="三水区申领失业保险金（按月领）", answer="请阅读原文"):
    listing = dict(kcode=code, name=title, updateTime="2026-12-01")
    info = dict(listing, publicContent="<p>详情</p>", createTime="2025-01-01")
    q = dict(id="1", question="如何申领？", answer=answer, orderNum=1, updateTime="2026-10-01")
    return make_article(listing, info, [q], [], [("source", 1798000000, "sample")])


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        init(self.db)
        self.addCleanup(self.db.close)

    def test_region_and_subtype(self):
        self.assertIsNone(classify("BSS00000000", "三水区申领一次性失业保险金（非本省户籍）"))
        self.assertEqual(classify("BSS00000000", "三水区《出生医学证明》补发"), ("440607", ["FS-007"]))
        with self.assertRaises(ValueError):
            classify("BSS00000000", "禅城区申领第二代居民身份证")
        g = dict(
            id="test",
            kind="guide",
            usage="reference",
            topic_ids=["FS-001"],
            region_code="440604",
            version="1",
            url="https://example.org/",
        )
        self.assertEqual(list(links([g] + family()))[0]["relation"], "topic_only")
        g["region_code"] = "440600"
        self.assertEqual(list(links([g] + family()))[0]["relation"], "city_reference")
        g["region_code"] = "440607"
        self.assertEqual(list(links([g] + family()))[0]["relation"], "same_region")

    def test_archive_update_and_missing(self):
        rows = family()
        save(self.db, rows, {})
        again = {}
        save(self.db, rows, again)
        self.assertEqual((again["unchanged"], again["new"]), (2, 0))
        update = {}
        save(self.db, family(answer="回答发生了变化"), update)
        self.assertEqual(update["changed"], 1)
        with self.assertRaises(ValueError):
            save(self.db, rows[:1], {})
        self.assertEqual(self.db.execute("SELECT count(*) FROM current").fetchone()[0], 2)
        self.assertEqual(self.db.execute("SELECT count(*) FROM history").fetchone()[0], 3)

        save(self.db, rows[:1], {}, archive_missing=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM current").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM history").fetchone()[0], 3)

    def test_exact_dedup_preserves_districts(self):
        data = family() + family("BCC00000012", "禅城区申领失业保险金（按月领）")
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            export(self.db, folder, data, {})
            unique = json.loads((folder / "faq_unique.jsonl").read_text(encoding="utf8"))
            self.assertEqual({x["region_code"] for x in unique["sources"]}, {"440607", "440604"})

    def test_budget_never_splits_family(self):
        c = Client(self.db)
        cards = {
            k: dict(kcode=k, name=r + "申领失业保险金（按月领）", updateTime="2026-12-01")
            for k, r in [("BSS00000199", "三水区"), ("BCC00000012", "禅城区")]
        }
        with (
            patch("govanswer.collection.__main__.discover", return_value=({}, cards)),
            patch.object(c, "article", return_value=(None, None, None)),
            patch(
                "govanswer.collection.__main__.make_article",
                side_effect=lambda x, *args: family(x["kcode"], x["name"]),
            ),
        ):
            rows, stats = collect(c, 3)
            self.assertEqual((len(rows), len(stats["deferred"])), (2, 1))
            save(self.db, rows, stats)
            rows, stats = collect(c, 4)
            save(self.db, rows, stats)
            self.assertEqual((stats["new"], stats["unchanged"]), (2, 2))

    def test_duplicate_page(self):
        c = Client(self.db)
        with patch.object(c, "fetch", return_value=(2, [dict(kcode="A")])):
            with self.assertRaisesRegex(ValueError, "重复页"):
                c.search("失业保险金")

    def test_cache_after_interruption(self):
        with tempfile.TemporaryDirectory() as root:
            db = sources.connect(Path(root))
            self.addCleanup(db.close)
            c = Client(db)
            with patch.object(sources.subprocess, "run") as run:
                run.return_value.returncode = 0
                run.return_value.stdout = b'{"data": [1]}'
                c.fetch(sources.GD, lambda d: d["data"])
                self.assertEqual(Client(db, offline=True).fetch(sources.GD, lambda d: d["data"]), [1])
                self.assertEqual(run.call_count, 1)

    def test_pdf_date_and_materials(self):
        text = "序号 材料名称 材料要求\n1 委托书\n原件：1\n复印件：0\n非必要\n其他要求：代办提供\n广东政务服务网\n2\n下载日期: 2026-12-21\n收费项目信息"
        cleaned, items = pdf_sections(text)
        self.assertEqual(items[0]["necessity_raw"], "非必要")
        self.assertIn("代办提供", items[0]["text"])
        self.assertEqual(cleaned, pdf_sections(text.replace("12-21", "12-28"))[0])
        with self.assertRaises(ValueError):
            pdf_sections(text.replace("复印件", "错误字段"))

    def test_faq_visibility(self):
        code = "BSS00000199"
        info = dict(kcode=code, name="标题", publicContent="正文", delFlag=0)
        data = iter(
            [
                info,
                [
                    dict(kcode=code, isPublic=1, delFlag="0"),
                    dict(kcode=code, isPublic=0, delFlag=0),
                    dict(kcode=code, isPublic="1", delFlag=1),
                ],
                [],
            ]
        )
        c = Client(self.db)
        with patch.object(
            c, "fetch", side_effect=lambda url, fn: fn(dict(code="200", result=True, data=next(data)))
        ):
            self.assertEqual(len(c.article(code)[1]), 1)
