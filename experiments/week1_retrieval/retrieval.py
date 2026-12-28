# -*- coding: utf-8 -*-
"""两种检索器：关键词检索（BM25）和 向量检索（默认百炼，可选本地 bge）。

约定两个类都有同一个方法：
    search(query, top_k) -> [(score, 块在 chunks 列表里的下标), ...]
分数从高到低，只返回命中的块。
"""

import json
import math
import re
from pathlib import Path

import numpy as np

from embeddings import make_embedder, normalize_vectors, resolve_embedding_config

_CJK = re.compile(r"[\u4e00-\u9fff]")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+")


def tokenize(text):
    """中文按字符二元组（bigram）切，英文数字按连续串切。

    例：“失业保险金” -> ["失业", "业保", "保险", "险金"]。
    先不引入 jieba，少一个依赖；后续可以把这里换成 jieba 分词。
    """
    tokens = []
    for m in _TOKEN_RE.finditer(text or ""):
        piece = m.group(0).lower()
        if _CJK.match(piece):
            if len(piece) == 1:
                tokens.append(piece)
            else:
                tokens.extend(piece[i:i + 2] for i in range(len(piece) - 1))
        else:
            tokens.append(piece)
    return tokens


class BM25Index:
    """关键词检索：手写 BM25（一种按词频 + 逆文档频率打分的经典算法）。"""

    def __init__(self, chunks, k1=1.5, b=0.75):
        self.chunks = chunks
        self.k1 = k1
        self.b = b
        self.doc_tf = []      # 每块的 词 -> 出现次数
        self.doc_len = []     # 每块的 词数
        df = {}
        for c in chunks:
            toks = tokenize(c["search_text"])
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            self.doc_tf.append(tf)
            self.doc_len.append(len(toks))
            for t in tf:
                df[t] = df.get(t, 0) + 1
        self.N = len(chunks)
        self.avgdl = (sum(self.doc_len) / self.N) if self.N else 1.0
        # 逆文档频率：一个词在越少的块里出现，越“值钱”
        self.idf = {
            t: math.log(1 + (self.N - d + 0.5) / (d + 0.5))
            for t, d in df.items()
        }

    def search(self, query, top_k=5):
        q_tokens = tokenize(query)
        scores = []
        for idx in range(self.N):
            tf = self.doc_tf[idx]
            dl = self.doc_len[idx]
            s = 0.0
            for t in q_tokens:
                f = tf.get(t)
                if not f:
                    continue
                idf = self.idf.get(t, 0.0)
                s += idf * f * (self.k1 + 1) / (
                    f + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
                )
            if s > 0:
                scores.append((s, idx))
        scores.sort(key=lambda x: (-x[0], x[1]))
        return scores[:top_k]

    def save(self, path):
        data = {
            "k1": self.k1,
            "b": self.b,
            "N": self.N,
            "avgdl": self.avgdl,
            "idf": self.idf,
            "docs": [
                {"chunk_id": c["chunk_id"], "len": dl, "tf": tf}
                for c, dl, tf in zip(self.chunks, self.doc_len, self.doc_tf)
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path, chunks):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        obj = cls.__new__(cls)
        obj.chunks = chunks
        obj.k1 = data["k1"]
        obj.b = data["b"]
        obj.N = data["N"]
        obj.avgdl = data["avgdl"]
        obj.idf = data["idf"]
        obj.doc_len = [d["len"] for d in data["docs"]]
        obj.doc_tf = [d["tf"] for d in data["docs"]]
        return obj


class VectorIndex:
    """向量检索：默认用百炼 text-embedding-v3，按余弦相似度排序。

    旧版本使用本地 BAAI/bge-small-zh-v1.5（512 维），可以通过
    provider="local" 切回去。
    """

    def __init__(self, chunks, provider=None, model=None, dimension=None):
        self.chunks = chunks
        self.provider, self.model_name, self.dimension = resolve_embedding_config(
            provider, model, dimension
        )
        self.embedder = make_embedder(self.provider, self.model_name, self.dimension)
        self.vectors = None

    def build(self, show_progress_bar=True):
        texts = [c["search_text"] for c in self.chunks]
        vectors = self.embedder.encode(
            texts,
            text_type="document",
            normalize_embeddings=True,
            show_progress_bar=show_progress_bar,
        )
        self.vectors = normalize_vectors(vectors)
        if self.provider == "dashscope" and self.vectors.shape[1] != self.dimension:
            raise RuntimeError(
                "百炼返回了 %d 维向量，但配置的是 %d 维"
                % (self.vectors.shape[1], self.dimension)
            )
        self.dimension = int(self.vectors.shape[1])
        return self.vectors

    def search(self, query, top_k=5):
        if self.vectors is None:
            raise RuntimeError("向量索引还没有加载或构建")
        qv = self.embedder.encode(
            [query],
            text_type="query",
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]
        qv = normalize_vectors(qv)
        if self.vectors.shape[1] != qv.shape[0]:
            raise RuntimeError(
                "查询向量维度(%d)和文档向量维度(%d)不一致。"
                "请检查 data/embedding_meta.json，或用 build_kb.py 重新建向量。"
                % (qv.shape[0], self.vectors.shape[1])
            )
        sims = self.vectors @ qv
        order = np.argsort(-sims)[:top_k]
        return [(float(sims[i]), int(i)) for i in order]

    def save(self, path):
        if self.vectors is None:
            raise RuntimeError("还没有构建向量")
        np.save(path, self.vectors.astype("float32"))

    def load_vectors(self, path):
        self.vectors = np.load(path).astype("float32")
        self.dimension = int(self.vectors.shape[1])
        return self.vectors

    def metadata(self):
        return {
            "provider": self.provider,
            "model": self.model_name,
            "dimension": int(self.dimension),
            "normalized": True,
            "query_text_type": "query",
            "document_text_type": "document",
        }
