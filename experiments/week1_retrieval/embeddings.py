# -*- coding: utf-8 -*-
"""文本向量模型：默认用阿里云百炼，也可切回本地 bge 小模型。

默认：
    提供方 provider = "dashscope"
    模型   model    = "text-embedding-v3"
    维度   dimension = 1024

本地备用：
    provider = "local"
    model    = "BAAI/bge-small-zh-v1.5"（512 维）

API Key 读取顺序：
    1. 环境变量 DASHSCOPE_API_KEY（百炼官方变量名）
    2. 环境变量 DASH_SCOPE_API_KEY（本项目之前使用的变量名）
    3. 当前目录下的 .env 文件（可选，不会被提交到 GitHub）
    4. Windows 用户/系统环境变量（当前进程还没继承时兜底）
"""

import os
import time
from pathlib import Path

import numpy as np

DEFAULT_PROVIDER = "dashscope"
DASHSCOPE_MODEL = "text-embedding-v3"
DASHSCOPE_DIMENSION = 1024
LOCAL_MODEL = "BAAI/bge-small-zh-v1.5"
LOCAL_DIMENSION = 512
DASHSCOPE_BATCH_SIZE = 10

_ENV_FILE = Path(__file__).resolve().parent / ".env"
_ENV_LOADED = False


def load_dotenv_once():
    """读取同目录 .env（可选），只补充环境变量里还没有的项。"""
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    _ENV_LOADED = True
    if not _ENV_FILE.is_file():
        return
    for raw_line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip().strip('"').strip("'")
        if name and value and not os.environ.get(name):
            os.environ[name] = value


def _read_windows_env(name):
    """读取 Windows 注册表里的用户/系统环境变量。

    有时变量刚刚设置，但当前程序启动得早，进程里还没有继承到。
    """
    if os.name != "nt":
        return None
    try:
        import winreg
    except ImportError:
        return None

    locations = [
        (winreg.HKEY_CURRENT_USER, "Environment"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root, subkey in locations:
        try:
            with winreg.OpenKey(root, subkey) as key:
                value, _ = winreg.QueryValueEx(key, name)
                if value and str(value).strip():
                    return str(value).strip()
        except OSError:
            continue
    return None


def get_dashscope_api_key():
    """返回百炼 API Key；找不到时给出明确提示，不打印 Key 本身。"""
    load_dotenv_once()
    for name in ("DASHSCOPE_API_KEY", "DASH_SCOPE_API_KEY"):
        value = os.environ.get(name) or _read_windows_env(name)
        if value and str(value).strip():
            return str(value).strip()
    raise RuntimeError(
        "没有找到阿里云百炼 API Key。请设置环境变量 DASHSCOPE_API_KEY"
        "（或 DASH_SCOPE_API_KEY），也可以在项目目录放一个 .env 文件；"
        "不要把真实 Key 提交到 GitHub。"
    )


def normalize_vectors(vectors):
    """把向量按行做 L2 归一化，之后点积就等于余弦相似度。"""
    arr = np.asarray(vectors, dtype="float32")
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        return arr / norm if norm else arr
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return arr / norms


class DashScopeEmbedder:
    """阿里云百炼文本嵌入。文档和问题使用不同的 text_type。"""

    def __init__(self, model=DASHSCOPE_MODEL, dimension=DASHSCOPE_DIMENSION,
                 batch_size=None, max_retries=4):
        self.model = model
        self.dimension = int(dimension)
        try:
            self.batch_size = int(
                batch_size or os.environ.get("GOV_KB_DASHSCOPE_BATCH_SIZE")
                or DASHSCOPE_BATCH_SIZE
            )
        except ValueError:
            self.batch_size = DASHSCOPE_BATCH_SIZE
        self.batch_size = max(1, self.batch_size)
        self.max_retries = max_retries
        self._api_key = None

    def _get_api_key(self):
        if self._api_key is None:
            self._api_key = get_dashscope_api_key()
        return self._api_key

    def _embed_batch(self, TextEmbedding, batch, text_type):
        last_error = "未知错误"
        for attempt in range(self.max_retries):
            try:
                response = TextEmbedding.call(
                    model=self.model,
                    input=list(batch),
                    dimension=self.dimension,
                    text_type=text_type,
                    api_key=self._get_api_key(),
                )
                if response.status_code == 200 and response.output:
                    items = sorted(
                        response.output.get("embeddings", []),
                        key=lambda item: item.get("text_index", 0),
                    )
                    if len(items) != len(batch):
                        raise RuntimeError(
                            "百炼返回了 %d 条向量，但本批有 %d 条输入"
                            % (len(items), len(batch))
                        )
                    return [item["embedding"] for item in items]
                last_error = "status=%s code=%s message=%s" % (
                    response.status_code,
                    getattr(response, "code", ""),
                    getattr(response, "message", ""),
                )
            except Exception as exc:  # 网络、限流、服务端错误都重试
                last_error = "%s: %s" % (type(exc).__name__, exc)
            if attempt + 1 < self.max_retries:
                time.sleep(min(2 ** attempt, 8))
        raise RuntimeError(
            "百炼 embedding 调用失败（模型 %s，%d 条输入）：%s"
            % (self.model, len(batch), last_error)
        )

    def encode(self, texts, text_type="document",
               normalize_embeddings=True, show_progress_bar=False):
        texts = list(texts)
        if not texts:
            return np.zeros((0, self.dimension), dtype="float32")
        try:
            from dashscope import TextEmbedding
        except ImportError as exc:
            raise RuntimeError(
                "使用百炼 embedding 需要安装 dashscope：pip install dashscope"
            ) from exc

        vectors = []
        total = len(texts)
        for start in range(0, total, self.batch_size):
            batch = texts[start:start + self.batch_size]
            vectors.extend(self._embed_batch(TextEmbedding, batch, text_type))
            if show_progress_bar:
                print("  百炼嵌入：%d/%d" % (min(start + len(batch), total), total),
                      flush=True)
        result = np.asarray(vectors, dtype="float32")
        if normalize_embeddings:
            result = normalize_vectors(result)
        return result


class LocalBGEEmbedder:
    """本地 bge-small-zh-v1.5（可选备用，需要 sentence-transformers）。"""

    def __init__(self, model=LOCAL_MODEL):
        self.model_name = model
        self.model = None

    def _get_model(self):
        if self.model is None:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise RuntimeError(
                    "使用本地模型需要安装 sentence-transformers 和 torch："
                    "pip install -r requirements-local.txt"
                ) from exc
            try:
                self.model = SentenceTransformer(
                    self.model_name, local_files_only=True
                )
            except TypeError:  # 兼容老版本
                self.model = SentenceTransformer(self.model_name)
        return self.model

    def encode(self, texts, text_type="document",
               normalize_embeddings=True, show_progress_bar=False):
        texts = list(texts)
        if not texts:
            return np.zeros((0, LOCAL_DIMENSION), dtype="float32")
        vectors = self._get_model().encode(
            texts,
            normalize_embeddings=normalize_embeddings,
            show_progress_bar=show_progress_bar,
        )
        return np.asarray(vectors, dtype="float32")


def resolve_embedding_config(provider=None, model=None, dimension=None):
    """统一解释命令行参数 / 环境变量，返回 (provider, model, dimension)。"""
    load_dotenv_once()
    provider = (provider or os.environ.get("GOV_KB_EMBEDDING_PROVIDER")
                or DEFAULT_PROVIDER).strip().lower()
    if provider in ("bge", "local-bge", "sentence-transformers"):
        provider = "local"
    if provider not in ("dashscope", "local"):
        raise ValueError(
            "provider 只能是 dashscope 或 local，收到：%r" % provider
        )

    if provider == "dashscope":
        model = model or os.environ.get("GOV_KB_EMBEDDING_MODEL") or DASHSCOPE_MODEL
        if dimension is None:
            dimension = os.environ.get("GOV_KB_EMBEDDING_DIM") or DASHSCOPE_DIMENSION
        dimension = int(dimension)
    else:
        model = model or os.environ.get("GOV_KB_EMBEDDING_MODEL") or LOCAL_MODEL
        if dimension is None:
            dimension = os.environ.get("GOV_KB_EMBEDDING_DIM") or LOCAL_DIMENSION
        dimension = int(dimension)
    return provider, model, dimension


def make_embedder(provider=None, model=None, dimension=None):
    provider, model, dimension = resolve_embedding_config(provider, model, dimension)
    if provider == "dashscope":
        return DashScopeEmbedder(model=model, dimension=dimension)
    return LocalBGEEmbedder(model=model)
