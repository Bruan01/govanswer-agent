"""Local Chinese passage encoder. No model downloads or remote query calls at runtime."""

from hashlib import sha256
from pathlib import Path
from threading import Lock
from urllib.request import urlopen

MODEL = "bge-small-zh-v1.5"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
IDENTITY = f"Xenova/{MODEL}@{REVISION}/quantized-cls-v1"
DIM = 512
VOCAB_SHA256 = "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26"
FILES = {
    "tokenizer.json": VOCAB_SHA256,
    "onnx/model_quantized.onnx": "15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc",
}


def model_files(data_dir, download=False):
    folder = Path(data_dir) / "models" / MODEL
    for name, digest in FILES.items():
        path = folder / Path(name).name
        if path.is_file() and sha256(path.read_bytes()).hexdigest() == digest:
            continue
        if not download:
            raise ValueError("本地向量模型缺失或版本不符，请运行 govanswer rag-model。")
        folder.mkdir(parents=True, exist_ok=True)
        url = f"https://huggingface.co/Xenova/{MODEL}/resolve/{REVISION}/{name}"
        with urlopen(url, timeout=90) as response:
            content = response.read(32 * 1024 * 1024)
        if sha256(content).hexdigest() != digest:
            raise ValueError(f"模型文件校验失败：{name}")
        path.write_bytes(content)
    return folder


def literal(vector):
    return "[" + ",".join(format(v, ".8g") for v in vector) + "]"


class Encoder:
    def __init__(self, data_dir):
        folder = model_files(data_dir)
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise ValueError("请安装向量依赖：python -m pip install -e '.[postgres,vector]'") from exc

        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=512)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 3
        self.session = ort.InferenceSession(str(folder / "model_quantized.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.lock = Lock()

    def encode(self, texts):
        import numpy as np

        with self.lock:
            tokens = self.tokenizer.encode_batch(texts)
            inputs = {key: np.asarray([getattr(t, attr) for t in tokens], dtype=np.int64)
                      for key, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                        ("token_type_ids", "type_ids"))}
            hidden = self.session.run(["last_hidden_state"], inputs)[0][:, 0, :]
        norm = np.linalg.norm(hidden, axis=1, keepdims=True)
        if hidden.shape != (len(texts), DIM) or not np.isfinite(norm).all() or (norm == 0).any():
            raise ValueError("向量输出异常。")
        return hidden / norm

    def query(self, text):
        return literal(self.encode(["为这个句子生成表示以用于检索相关文章：" + text[-480:]])[0])

    def passages(self, evidence):
        rows = sorted(evidence.values(), key=lambda x: len(x.text))
        vectors = {}
        for start in range(0, len(rows), 12):
            batch = rows[start:start + 12]
            texts = [f"{hit.title[:60]} {hit.section[:42]}\n{hit.text}" for hit in batch]
            for item, vector in zip(batch, self.encode(texts)):
                vectors[item.chunk_id] = literal(vector)
        return vectors


def fuse(lexical, semantic):
    """Reciprocal rank fusion. Both inputs are already scoped and ordered."""
    scores = {}
    # Questions paraphrase FAQ titles more often than document names.
    # Use only retrieved metadata here, never the expected source or label.
    faq = semantic and semantic[0].get("kind") == "faq"
    weights = (1.0, 2.0) if faq else (1.5, 1.0)
    for ranked, weight in zip((lexical, semantic), weights):
        for rank, row in enumerate(ranked, 1):
            key = row["id"]
            scores[key] = scores.get(key, 0) + weight / (1 + rank)
    return sorted(scores, key=scores.get, reverse=True)
