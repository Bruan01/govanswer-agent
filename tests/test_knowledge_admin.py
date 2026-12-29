"""Admin knowledge projections and optional isolated PostgreSQL integration."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import uuid

from govanswer.app.knowledge import knowledge_view
from govanswer.kg.explorer import explorer
from govanswer.retrieval.foshan import FoshanCorpus
from govanswer.retrieval.postgres import PostgresCorpus, connection_string, import_snapshot


class GraphBrowserTests(unittest.TestCase):
    def test_graph_search_and_bidirectional_navigation(self):
        graph = explorer()
        self.assertEqual(graph.stats["nodes"], sum(graph.stats["counts"].values()))
        self.assertEqual(graph.stats["edges"] * 2, sum(map(len, graph.edges.values())))
        first = graph.page("Matter", "失业保险金", 1, 1)["items"][0]
        self.assertEqual(first["id"], "M-FS-001")
        self.assertNotIn("properties", first)
        a, b = [graph.neighbors(first["id"], "REQUIRES_MATERIAL", page, 3, page) for page in (1, 2)]
        self.assertEqual(len(a["items"]), 3)
        self.assertFalse({x["id"] for x in a["items"]} & {x["id"] for x in b["items"]})
        self.assertNotEqual(a["evidence"], b["evidence"])
        link = a["items"][0]
        self.assertTrue(link["outgoing"])
        target = graph.neighbors(link["node"]["id"], link["relation"], 1, 6, 1)
        self.assertTrue(any(x["node"] == first and not x["outgoing"] for x in target["items"]))

    def test_default_does_not_require_postgres(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"GOVANSWER_RAG_DSN": ""}):
            self.assertIsNone(connection_string(directory))


@unittest.skipUnless(os.getenv("GOVANSWER_TEST_POSTGRES") == "1", "Needs local PostgreSQL with CREATEDB")
class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from psycopg import sql

        dsn = connection_string("var")
        name = "test_govanswer_" + uuid.uuid4().hex
        admin = psycopg.connect(dsn, autocommit=True)
        cls.addClassCleanup(admin.close)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        cls.addClassCleanup(admin.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        cls.dsn = make_conninfo(dsn, dbname=name)
        cls.directory = TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        path = Path(cls.directory.name)
        for kind, title, status in (
            ("article", "出生证明遗失补发", "reference"), ("material", "申请表", "reference"),
            ("guide", "社会保障卡补领", "reference"), ("faq", "暂停使用", "hold"),
            ("faq", "历史活动", "event_specific"),
        ):
            row = dict(kind=kind, title=title, id=kind + status, region="佛山市南海区", region_code="440605",
                       topic_ids=["FS-007" if kind == "article" else "FS-003"], usage=status,
                       text=title + "\n" + "申请材料说明\n" * 300, position=1, url="https://example.org/guide")
            with (path / (kind + "s.jsonl")).open("a", encoding="utf-8") as file:
                file.write(json.dumps(row) + "\n")
        cls.files = FoshanCorpus(path)
        import_snapshot(cls.dsn, path)
        cls.pg = PostgresCorpus(cls.dsn)
        cls.addClassCleanup(cls.pg.close)

    def test_search_and_pagination(self):
        stats = knowledge_view("rag/stats", "", self.pg)
        self.assertEqual((stats["total"], stats["indexed"]), (5, 3))
        pages, cursor = [], ""
        while True:
            page = knowledge_view("rag", "limit=2&after=" + cursor, self.pg)
            self.assertLessEqual(len(page["items"]), 2)
            pages.extend(page["items"])
            cursor = page["next"]
            if not cursor:
                break
        self.assertEqual(len(pages), 5)
        self.assertEqual(len({r["id"] for r in pages}), 5)
        for item in pages:
            self.assertFalse({"body", "metadata", "preview", "evidence"} & item.keys())
        self.assertEqual(self.pg.page(q="%")["items"], [])
        item, = self.pg.page(region="440605", topic="FS-007", q="遗失", kind="article")["items"]
        first = self.pg.detail(item["id"], 1)
        second = self.pg.detail(item["id"], 2, 2)
        self.assertNotEqual(first["evidence"]["lines"], second["evidence"]["lines"])
        self.assertEqual(len(first["preview"]), 1200)
        self.assertNotEqual(first["preview"], second["preview"])
        held, = self.pg.page(status="hold")["items"]
        self.assertIsNone(self.pg.detail(held["id"], 1)["evidence"])
        for matter, query in (("FS-003", "社保卡丢了"), ("FS-007", "出生证明补发")):
            self.assertTrue(self.pg.search(matter, query, "440605"))
            self.assertEqual(self.pg.search(matter, query, "440605"), self.files.search(matter, query, "440605"))
            self.assertFalse(self.pg.search(matter, query, "440607"))

    def test_incomplete_import_rolls_back(self):
        path = Path(self.directory.name)
        (path / "summary.json").write_text('{"total": 12}', encoding="utf-8")
        with self.assertRaises(ValueError):
            import_snapshot(self.dsn, path)
        self.assertEqual(self.pg.stats()["total"], 5)
        self.assertEqual(len(self.pg.page()["items"]), 5)
