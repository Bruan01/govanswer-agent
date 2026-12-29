"""Source boundaries, fusion and optional pgvector integration."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from govanswer.contracts import Evidence
from govanswer.retrieval.foshan import scoped_query, select_hits
from govanswer.retrieval.passages import passages
from govanswer.retrieval.vectors import Encoder, fuse, model_files


class PassageTests(unittest.TestCase):
    def test_guide_skips_pdf_noise_and_template_but_keeps_verbatim_condition(self):
        row = dict(kind="guide", title="申请", quality_flags=["pdf_only", "template_review"],
                   text="页眉\n受理条件\n必须本人到场。\n办理流程\n网上办理流程\n未开放档案\n材料清单\n姓名")
        (section, lines, body), = passages(row)
        self.assertEqual((section, lines.start, lines.end, body), ("受理条件", 2, 3, "受理条件\n必须本人到场。"))
        self.assertFalse(list(passages(dict(kind="guide", title="只有标题"))))

    def test_article_headings_and_long_faq(self):
        text = "一、办理材料\n交原件。\n二、办理时限\n当天办结。"
        a, b = passages(dict(kind="article", title="业务", text=text))
        self.assertEqual(a[2], "一、办理材料\n交原件。")
        self.assertEqual((b[0], b[1].start, b[1].end), ("二、办理时限", 3, 4))
        answer = "可继续领取养老保险待遇。" * 82
        faq = dict(kind="faq", title="还可以领吗？", text="还可以领吗？\n" + answer)
        chunks = list(passages(faq))
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(c[2] for c in chunks), faq["text"])
        self.assertTrue(all(c[2].endswith("。") and c[1].end == 2 for c in chunks))

    def test_material_and_short_qa_stay_together(self):
        for kind in ("material", "faq"):
            row = dict(kind=kind, title="身份证", text="身份证\n原件：1\n复印件：0", position=2)
            (_, lines, body), = passages(row)
            self.assertEqual((body, lines.start, lines.end), (row["text"], 1, 3))

    def test_rank_fusion_uses_ranks_and_allows_semantic_only(self):
        def items(keys):
            return [{"id": key} for key in keys]
        self.assertEqual(fuse(items("ab"), items("bc")), ["b", "a", "c"])
        self.assertEqual(fuse(items("abcde"), items("e"))[0], "a")
        self.assertEqual(fuse([], items("za")), ["z", "a"])

    def test_scoped_query_only_strips_selected_prefix(self):
        self.assertEqual(scoped_query("佛山市三水区 今天会下雨吗", "440607"), "今天会下雨吗")
        self.assertEqual(scoped_query("佛山市本级 社保卡", "440600"), "社保卡")
        self.assertEqual(scoped_query("在南海区参保能在三水办吗", "440607"), "在南海区参保能在三水办吗")
        self.assertEqual(scoped_query("三水区", "440607"), "")

    def test_duplicate_faq_passages_do_not_crowd_out_other_sources(self):
        def faq(key, text):
            return Evidence("", "", "https://example.org/", "官方问答", None, text, title="问", source_id=key)
        hits = select_hits("FS-001", [faq("a", "一"), faq("a", "二"), faq("b", "一"), faq("c", "三")])
        self.assertEqual([h.source_id for h in hits], ["a", "c"])

    def test_faq_rank_weight_is_chosen_from_the_returned_source(self):
        lexical = [{"id": "a"}]
        self.assertEqual(fuse(lexical, [{"id": "b", "kind": "faq"}]), ["b", "a"])
        self.assertEqual(fuse(lexical, [{"id": "b", "kind": "material"}]), ["a", "b"])

    def test_missing_model_never_downloads_at_runtime(self):
        with TemporaryDirectory() as path, self.assertRaises(ValueError):
            model_files(path)


@unittest.skipUnless(os.getenv("GOVANSWER_TEST_VECTOR") == "1", "Needs pgvector, CREATEDB and local model")
class VectorTests(unittest.TestCase):
    def test_local_embedding_and_scoped_search(self):
        import json
        import uuid
        import psycopg
        from psycopg import sql
        from psycopg.conninfo import make_conninfo
        from govanswer.app.knowledge import knowledge_view
        from govanswer.retrieval.postgres import PostgresCorpus, connection_string, import_snapshot

        dsn = connection_string("var")
        name = "test_vector_" + uuid.uuid4().hex
        admin = psycopg.connect(dsn, autocommit=True)
        self.addCleanup(admin.close)
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        self.addCleanup(admin.execute, sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
        dsn = make_conninfo(dsn, dbname=name)
        with TemporaryDirectory() as path:
            for kind, status, region, matter in (
                ("guide", "reference", "440607", "FS-001"), ("material", "reference", "440605", "FS-001"),
                ("article", "reference", "440607", "FS-003"), ("faq", "hold", "440607", "FS-001"),
            ):
                row = dict(kind=kind, title="失业保险金", id=kind, region_code=region, region="佛山市",
                           topic_ids=[matter], usage=status, text="受理条件\n失业保险金申请条件和失业登记。",
                           position=1, url="https://example.org/guide")
                Path(path, kind + "s.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
            stats = import_snapshot(dsn, path, encoder=Encoder("var"))
            self.assertEqual((stats["vectors"], stats["dimensions"]), (3, 512))
            pg = PostgresCorpus(dsn)
            self.addCleanup(pg.close)
            self.assertEqual({h.source_id for h in pg.discover("失业保险金")}, {"guide", "article"})
            self.assertFalse(pg.discover("失业保险金", "440608"))
            result = knowledge_view("rag/search", "topic=FS-001&region=440607&q=失业保险金申请条件", pg)
            hit, = result["items"]
            self.assertEqual(hit["id"], "guide")
            self.assertEqual(set(hit["ranks"]), {"bm25", "cosine"})
            params = "topic=FS-001&region=440607&q=三水区失业保险金申请条件&mode="
            for mode, channels in (("bm25", {"bm25"}), ("vector", {"cosine"}), ("hybrid", {"bm25", "cosine"})):
                test, = knowledge_view("rag/search", params + mode, pg)["items"]
                self.assertEqual(set(test["ranks"]), channels)
                self.assertEqual(test["id"], "guide")
            with self.assertRaises(ValueError):
                knowledge_view("rag/search", params + "any", pg)
            self.assertFalse(pg.search("FS-001", "三水区", "440607"))
            self.assertFalse(pg.search("FS-001", "失业保险金", "440608"))
            with self.assertRaises(ValueError):
                knowledge_view("rag/search", "q=失业保险金", pg)
            offline = PostgresCorpus(dsn, path)
            self.addCleanup(offline.close)
            self.assertFalse(offline.stats()["hybrid"])
            with self.assertRaises(ValueError):
                knowledge_view("rag/search", params + "vector", offline)
            self.assertTrue(offline.search("FS-001", "失业保险金", "440607"))
            import_snapshot(dsn, path)
            self.assertFalse(pg.stats()["hybrid"])
            with self.assertRaises(ValueError):
                knowledge_view("rag/search", params + "hybrid", pg)
            self.assertTrue(pg.search("FS-001", "失业保险金", "440607"))
            with psycopg.connect(dsn) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM govanswer.embeddings").fetchone()[0], 0)
