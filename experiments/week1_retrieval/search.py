# -*- coding: utf-8 -*-
"""给一个问题，返回相关原文、所属事项、原文位置和相关程度。

这是对外提供的检索入口。楷川那边可以直接这样用：

    from search import search
    results = search("新生儿首次签发出生医学证明要哪些材料？", k=3)

每个结果是一个 dict：
    rank        排名（1 起）
    score       相关程度（BM25 分数 或 余弦相似度，见 score_type）
    score_type  "bm25" 或 "cosine"
    chunk_id    块编号
    doc_id      事项编号，如 FS-001
    title       事项名称
    section     大节
    subsection  小节
    line_start / line_end  原文行号
    text        原文片段

向量检索的模型由 data/embedding_meta.json 记录（当前默认是阿里云百炼
text-embedding-v3）；建库时用哪个模型，检索时就用哪个模型编码问题。

命令行用法：
    python search.py "新生儿出生证明要什么材料" --method vector --split struct --k 3
"""

import argparse
import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from retrieval import BM25Index, VectorIndex  # noqa: E402


class GovSearcher:
    def __init__(self, data_dir=None):
        self.data_dir = Path(data_dir) if data_dir else _HERE / "data"
        self._cache = {}

    def _embedding_meta(self):
        meta_path = self.data_dir / "embedding_meta.json"
        if not meta_path.is_file():
            return {}
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def _load(self, split, method):
        key = (split, method)
        if key in self._cache:
            return self._cache[key]
        chunks_path = self.data_dir / ("chunks_%s.jsonl" % split)
        with open(chunks_path, encoding="utf-8") as f:
            chunks = [json.loads(line) for line in f if line.strip()]
        if method == "bm25":
            index = BM25Index.load(self.data_dir / ("bm25_%s.json" % split), chunks)
        elif method == "vector":
            meta = self._embedding_meta()
            # 旧版数据没有 meta，按原来的本地 bge 处理
            index = VectorIndex(
                chunks,
                provider=meta.get("provider", "local"),
                model=meta.get("model"),
                dimension=meta.get("dimension"),
            )
            index.load_vectors(self.data_dir / ("vectors_%s.npy" % split))
        else:
            raise ValueError("method 只能是 bm25 或 vector，收到：%r" % (method,))
        self._cache[key] = (chunks, index)
        return chunks, index

    def search(self, query, k=5, split="struct", method="vector"):
        chunks, index = self._load(split, method)
        hits = index.search(query, top_k=k)
        results = []
        for rank, (score, idx) in enumerate(hits, 1):
            c = chunks[idx]
            results.append({
                "rank": rank,
                "score": round(float(score), 4),
                "score_type": "bm25" if method == "bm25" else "cosine",
                "chunk_id": c["chunk_id"],
                "doc_id": c["doc_id"],
                "title": c["title"],
                "section": c["section"],
                "subsection": c["subsection"],
                "line_start": c["line_start"],
                "line_end": c["line_end"],
                "text": c["text"],
            })
        return results


_default_searcher = None


def search(query, k=5, split="struct", method="vector"):
    """便捷函数：给一个问题(query)，返回前 k 条结果。"""
    global _default_searcher
    if _default_searcher is None:
        _default_searcher = GovSearcher()
    return _default_searcher.search(query, k=k, split=split, method=method)


def _print_results(query, results):
    print("问题：%s" % query)
    print("-" * 60)
    for r in results:
        loc = r["section"] + (" / " + r["subsection"] if r["subsection"] else "")
        print("[%d] %s=%.4f  %s  %s" % (r["rank"], r["score_type"], r["score"],
                                        r["doc_id"], r["title"]))
        print("    位置：%s  第 %d-%d 行" % (loc, r["line_start"], r["line_end"]))
        print("    原文：%s" % r["text"].replace("\n", " ")[:160])
        print()


def main():
    ap = argparse.ArgumentParser(description="政务知识库检索")
    ap.add_argument("query")
    ap.add_argument("--method", choices=["bm25", "vector"], default="vector")
    ap.add_argument("--split", choices=["fixed", "struct"], default="struct")
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()
    _print_results(args.query, search(args.query, k=args.k,
                                      split=args.split, method=args.method))


if __name__ == "__main__":
    main()
