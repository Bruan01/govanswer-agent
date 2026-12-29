<p align="center">
  <img src="docs/assets/govanswer.svg" width="88" height="88" alt="GovAnswer Agent 项目标识">
</p>

<h1 align="center">GovAnswer Agent</h1>

<p align="center">可查证、可连续追问的政务办事助手</p>

<p align="center">
  <a href="https://github.com/Bruan01/govanswer-agent/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Bruan01/govanswer-agent/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.9+" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&amp;logoColor=white"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/License-MIT-21886e"></a>
</p>

<p align="center">简体中文 · <a href="README.en.md">English</a></p>

GovAnswer Agent 将用户描述转成可更新的办理事实，通过知识图谱判断条件和材料，并附上办事指南的对应原文。当前多轮试点覆盖佛山市三水区的 **失业保险金申领（FS-001 v50）** 和 **出生医学证明首次签发（FS-002 v13）**。

## 快速开始

需要 Python 3.9 或更新版本。从仓库根目录运行：

```bash
git clone https://github.com/Bruan01/govanswer-agent.git
cd govanswer-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
govanswer serve --port 8000
```

打开 [聊天网页](http://127.0.0.1:8000)。网页默认使用 ReAct，在 [管理后台](http://127.0.0.1:8000/admin) 保存 API Key 和模型一次即可。终端可运行 `govanswer chat --explain` 试用两项图谱规则。模型调度、HTTP 接口、自定义知识库和图谱命令见 [使用指南](docs/usage.md)。

可以在同一会话中发送以下三条消息：

1. 公司裁员了，我办了失业登记，也在找工作，能领失业保险金吗？
2. 累计交了一年半。
3. 更正一下，只交了十个月。

系统会按新缴费月数重新判断，询问以前是否还有未领完的期限，并给出相应指南原文。

## 模块与分工

| 负责人 | 源码目录 | 主要职责 |
| --- | --- | --- |
| 王毅 | [`interpretation/`](src/govanswer/interpretation) | 事项识别、事实抽取、更正和查询改写 |
| 刘俊杰 | [`retrieval/`](src/govanswer/retrieval) | 指南切分、BM25 检索和按版本行号取证 |
| 范彬 | [`kg/`](src/govanswer/kg) | 图谱构建、条件判断、材料规则和证据定位 |
| 林楷川 | [`app/`](src/govanswer/app) | 会话编排、ReAct、网页和管理后台 |

CLI 位于 `src/govanswer/cli.py`，模块共用数据类型位于 `src/govanswer/contracts.py`。团队共用 [数据和人工评测集](data/foshan/README.md)，采集工具位于 [`collection/`](src/govanswer/collection)，检索基准位于 [`experiments/week1_retrieval/`](experiments/week1_retrieval)。

三水试点按图谱指定的版本和行号取证。网页也可按事项和区划检索佛山参考资料，例如在南海补发出生医学证明，或查询领取失业保险金期间的医保问题。

## 开发与评测

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/foshan_eval.py --replay
```

- [模块接口与字段约定](docs/integration-contract-v1.md)
- [图谱构建与评测](docs/kg.md)
- [检索实验与复现步骤](experiments/week1_retrieval/README.md)
- [佛山数据采集](docs/foshan-collection.md)
- [贡献与 PR 审核流程](CONTRIBUTING.md)

## 当前范围

图谱包含 12 份指南，两项三水试点提供多轮条件判定。佛山首批采集有 958 条来源记录，其中 741 条标为参考，可在加载完整本机导出后检索。其余记录需核对发生日期或处于暂停使用状态。来源来自采集快照，办理前可打开回答附带的官方链接核对。详细配置见 [佛山资料接入](docs/usage.md#接入佛山采集资料)。

## 许可证

代码采用 [MIT License](LICENSE)。指南来源和数据使用说明见 [数据目录](data/foshan/README.md)。
