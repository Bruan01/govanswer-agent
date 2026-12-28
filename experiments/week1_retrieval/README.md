# 政务知识库检索实验

基于佛山市三水区 12 份办事指南，比较固定长度切分、结构切分与 BM25、向量检索的组合。检索结果包含事项名称、章节、小节、原文行号和原文片段。

## 快速复现

建议使用 Python 3.9+。在项目目录安装依赖并运行：

```powershell
python -m pip install -e ../..
python -m pip install -r requirements.txt
python -X utf8 build_kb.py
python -X utf8 evaluate.py
python -X utf8 search.py "出生医学证明丢了怎么补办？" --method bm25 --split fixed --k 3
```

建向量索引和执行向量检索需要 DashScope Key（`DASHSCOPE_API_KEY` 或 `DASH_SCOPE_API_KEY`）。可通过系统环境变量提供，也可在项目目录的 `.env` 中配置；不要提交真实 Key。若切换 `--provider` 或 `--model`，需重新建库。只用 BM25 时无需 Key。

## 实验结果

测试集包含王毅整理的 60 条单轮问题；另有 12 条多轮问题暂未计入指标。命中定义为事项编号一致，且检索块行号与金标证据行区间重叠。

| 切分 + 检索 | Top1 | Top3 |
| --- | ---: | ---: |
| fixed + bm25 | 60.0% | 91.7% |
| fixed + vector | **71.7%** | **91.7%** |
| struct + bm25 | 51.7% | 75.0% |
| struct + vector | 51.7% | 66.7% |

当前 `search()` 默认使用 `struct + vector`；基准集上 `fixed + vector` 的 Top1 较高。详细逐题结果和失败案例见 [`results/eval_report.md`](results/eval_report.md) 与 [`results/eval_details.json`](results/eval_details.json)。

## 调用检索

```python
from search import search

results = search(
    "新生儿首次签发出生医学证明要哪些材料？",
    k=3,
    split="fixed",
    method="vector",
)
for item in results:
    print(item["title"], item["section"], item["line_start"], item["line_end"])
    print(item["text"])
```

每条结果包含 `rank`、`score`、`score_type`、`doc_id`、`title`、`section`、`subsection`、`line_start`、`line_end` 和 `text`。行号对应 `guides/FS-xxx.md`。

## 项目内容

- `build_kb.py`：从 `guides/guides.jsonl` 重建两种切分及对应索引。
- [`chunking.py`](../../src/govanswer/retrieval/chunking.py)：固定 300 字、重叠 50 字切分；或按 `##` / `###` 标题结构切分。
- `retrieval.py`、`embeddings.py`：BM25 与向量索引及 embedding 接入。
- `search.py`、`evaluate.py`：调用接口和四种组合评测。
- `guides/`、`tests/`、`data/`、`results/`：指南、问题集、索引和实验产物。

## 局限

当前只评测 60 条单轮问题，未实现混合检索或重排序。金标按章节/小节标注，较大的固定切分块更容易与证据行区间重叠，因此命中率需结合逐题结果解读。接口是 Python 函数，尚未提供 HTTP 服务。
