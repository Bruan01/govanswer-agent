# -*- coding: utf-8 -*-
"""建立政务知识库（可以重复运行，每次都会从原始指南重建）。

用法：
    python -X utf8 build_kb.py
    python -X utf8 build_kb.py --provider local

它会做四件事：
  1. 读 guides/guides.jsonl 里的 12 份指南
  2. 用两种方法切分：fixed（固定 300 字）和 struct（按政务结构）
  3. 给每种切分各建两个索引：bm25（关键词）和 vector（默认百炼 embedding）
  4. 把块和索引写到 gov-kb/data/ 下
"""

import argparse
import json
import time
from pathlib import Path

from govanswer.retrieval.chunking import read_guides, struct_split, fixed_split, finalize_chunks
from embeddings import get_dashscope_api_key, resolve_embedding_config
from retrieval import BM25Index, VectorIndex

BASE_DIR = Path(__file__).resolve().parent
GUIDES_JSONL = BASE_DIR / "guides" / "guides.jsonl"
DATA_DIR = BASE_DIR / "data"
META_PATH = DATA_DIR / "embedding_meta.json"

# 固定切分的参数：每块 300 字，相邻块重叠 50 字
FIXED_CHUNK_SIZE = 300
FIXED_OVERLAP = 50


def write_chunks(chunks, path):
    with open(path, "w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")


def build_split(docs, split_name):
    """对 12 份指南做同一种切分，返回所有块。"""
    all_chunks = []
    for doc in docs:
        if split_name == "fixed":
            raw = fixed_split(doc, FIXED_CHUNK_SIZE, FIXED_OVERLAP)
        elif split_name == "struct":
            raw = struct_split(doc)
        else:
            raise ValueError(split_name)
        all_chunks.extend(finalize_chunks(raw, split_name))
    return all_chunks


def parse_args():
    parser = argparse.ArgumentParser(description="重建政务知识库")
    parser.add_argument(
        "--provider", choices=["dashscope", "local"], default=None,
        help="向量模型来源，默认 dashscope（阿里云百炼）；local 为本地 bge",
    )
    parser.add_argument("--model", default=None, help="覆盖默认 embedding 模型")
    parser.add_argument("--dimension", type=int, default=None,
                        help="覆盖默认向量维度")
    return parser.parse_args()


def main():
    args = parse_args()
    provider, model, dimension = resolve_embedding_config(
        args.provider, args.model, args.dimension
    )
    if provider == "dashscope":
        # 提前检查 Key，避免块都切完了才发现没配置
        get_dashscope_api_key()
    print("向量模型：%s / %s / %s 维" % (provider, model, dimension))

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    docs = read_guides(GUIDES_JSONL)
    print("读到指南：%d 份" % len(docs))

    embedding_meta = None
    chunk_counts = {}
    for split_name in ("fixed", "struct"):
        print("\n===== 切分方式：%s =====" % split_name)
        chunks = build_split(docs, split_name)
        chunk_counts[split_name] = len(chunks)
        lens = [len(c["text"]) for c in chunks]
        print("块数：%d，平均块长：%.1f 字，最短：%d，最长：%d"
              % (len(chunks), sum(lens) / len(lens), min(lens), max(lens)))

        chunks_path = DATA_DIR / ("chunks_%s.jsonl" % split_name)
        write_chunks(chunks, chunks_path)

        # 关键词索引 BM25
        t0 = time.time()
        bm25 = BM25Index(chunks)
        bm25.save(DATA_DIR / ("bm25_%s.json" % split_name))
        print("BM25 索引完成（%.2fs）" % (time.time() - t0))

        # 向量索引：默认百炼，可选本地 bge
        t0 = time.time()
        vec = VectorIndex(chunks, provider=provider, model=model,
                          dimension=dimension)
        vec.build(show_progress_bar=True)
        vec.save(DATA_DIR / ("vectors_%s.npy" % split_name))
        embedding_meta = vec.metadata()
        chunk_counts[split_name] = len(chunks)
        print("向量索引完成（%.2fs），向量形状：%s" % (time.time() - t0, vec.vectors.shape))

    if embedding_meta is not None:
        embedding_meta["chunks"] = chunk_counts
        embedding_meta["guides"] = "guides/guides.jsonl"
        META_PATH.write_text(
            json.dumps(embedding_meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print("\n向量模型信息已写入：%s" % META_PATH)

    print("\n建库完成，数据在：%s" % DATA_DIR)


if __name__ == "__main__":
    main()
