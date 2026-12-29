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

GovAnswer Agent 帮助用户用日常语言查询佛山市办事指南。用户可以先说所在区，再描述遇到的问题，随时插问或更正。涉及具体办事要求时，可展开引用核对原文。

- **分区查询** · 首批资料覆盖佛山市本级和五区，共 12 类事项。可查范围随地区和本地加载的数据而变。
- **逐步核对** · 三水区的失业保险金申领（FS-001 v50）和出生医学证明首次签发（FS-002 v13）支持图谱判定。系统会追问影响结论的缺失信息，并按指南版本和行号取证。

## 快速开始

需要 Python 3.9 或更新版本。以下命令适用于 macOS 和 Linux。

```bash
git clone https://github.com/Bruan01/govanswer-agent.git
cd govanswer-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
govanswer serve --port 8000
```

打开 [聊天网页](http://127.0.0.1:8000)。首次使用时，在 [管理后台](http://127.0.0.1:8000/admin) 设置管理员密码，保存硅基流动 API Key 并选择支持工具调用的模型。未配置模型时，网页使用本地流程。也可以运行 `govanswer chat --explain` 离线体验三水两项试点。

### 试一段多轮对话

在同一个在线会话中依次发送下列消息。

| 你说 | 可以观察什么 |
| --- | --- |
| 我在南海区，举三个能查的事项。 | 系统按当地目录列举事项，并记下展示顺序。 |
| 你是机器人吗？ | 模型可以直接回应，保留刚才的地区和列表。 |
| 那第二个怎么办？ | 系统按上次列表定位事项，查询南海区资料。 |
| 顺德区呢？ | 保留事项，改查顺德区。缺少当地依据时会提示核对。 |

### 模型和程序如何分工

网页默认使用 ReAct。模型参考近期问答（最多五轮）、当前申请人、已确认事实和待答问题，决定直接回复、查询目录、核对条件或检索指南。在三水区失业保险金试点中，如果用户把缴费月数从 18 个月更正为 10 个月，程序会依据用户原话更新记录，重新判断需要追问哪些条件。

在线模式会把近期问答、当前上下文及相关资料发送给配置的模型服务。程序保留图谱结论和必要追问，并检查模型摘要中的引用编号、数字和地区。办理前仍请打开官方链接核实。详见 [模型配置、工具轨迹与 HTTP 接口](docs/usage.md)。

在浏览器打开[交互架构图](docs/architecture.html)，可切换问候、离职原因澄清和跨区补卡三个例子。图谱按版本和行号取证。已明确事项和地区时可定向检索。对“失业后有哪些补贴”等开放问题，网页可以调用 `discover_services`，直接用问题搜索图谱事项名称和全库资料，按事项分散候选。未指定地区时保留各条资料的来源地区。文件模式使用 BM25，PostgreSQL 配好向量后会融合 BM25 和本地 BGE 排名。

新增事项可沿用导出格式，填写稳定的 `topic_ids`、标题、地区、来源链接和可引用正文，按下文步骤重新加载或导入。只有通过现有来源检查的 `reference` 内容进入检索。新编号无需加入模型枚举即可发现。遇到个人资格问题，系统能从受理条件原文中提取待确认条款，按用户回答继续追问。确定性的个人资格核验仍需单独配置规则。用 `PYTHONPATH=src python -m unittest discover -s tests -p test_discovery.py` 可验证新增事项、跨事项检索、地区追问和引用检查。

开放问题会先检索相关标题，再由模型拆成最多四项需求。各项独立检索，依据标题重合度、段落类型与原始排名重排，再轮流取各项证据。地区、引文和问题中的条件由程序从来源生成。没有向量模型时仍可用关键词检索，缺少在线模型时仅展示本地候选或专用规则结果。

可执行 `PYTHONPATH=src python scripts/discovery_eval.py --online`，通过临时本机 HTTP 服务回放六组九轮样例。依赖后台已配置的模型和本机 PostgreSQL 快照，会产生 API 用量。用 `--model` 临时选择模型，`--group 改口` 可单独复测更正。脚本检查引用编号、来源事项、地区、追问与更正状态，超时、回退或漏轮均不计通过。样例用于回归，无法估计真实流量中的准确率。

三水区办事问题会同时查图谱与检索资料，模型从可用原文中选答。网页显示引用、原文、同源提示和未采用的候选。详见[双路选答](docs/usage.md#kg-与-rag-双路选答)。

## 数据覆盖

[2026-12-28 首批快照](data/foshan/stage1/20261228/) 按来源记录计数，同一记录切成多个片段仍计一条。下表展示网页检索器分别加载两套数据时的结果。

| 资料类型 | 采集入库 | 公开仓库可检索 | 完整本地导出可检索 |
| --- | ---: | ---: | ---: |
| 办事指南 | 43 | 0 | 43 |
| 申请材料 | 180 | 180 | 180 |
| 知识条目 | 73 | 0 | 60 |
| 常见问答 | 662 | 0 | 458 |
| **合计** | **958** | **180** | **741** |

公开快照中的 43 份指南只有元数据，保留在后台供查看。公开材料仅有结构化摘要，本次公开快照导入未匹配到图谱逐字引文。两项试点另有随程序分发的固定版本指南。按 [采集说明](docs/foshan-collection.md) 在本机生成完整导出后，文件模式下重启网页服务即可加载 `var/foshan/export/`。完整导出中有 214 条需要核对业务发生日期，另有 3 条暂停使用，这两类均未进入检索。完整导出的 741 条参考记录共切分为 1,517 个片段。

采集库 `var/foshan/crawl.sqlite3` 保存来源和版本历史。应用库 `var/govanswer.sqlite3` 保存会话、模型配置和管理员密码哈希。两者都留在本地。

## 后台知识库

登录管理后台，点击 **知识库**。两个视图都只供查看。

- **知识图谱 · KG** 使用问答服务加载的图谱。按名称、编号或类型找节点，沿箭头查看相邻节点、关系类型、属性和指南原文。当前快照有 392 个节点和 434 条关系。
- **检索资料 · RAG** 使用 PostgreSQL。按地区、事项、类别和检索状态筛选，按标题或完整 ID 搜索。列表每页 10、20 或 50 条，打开详情才加载原文和检索片段。

图谱依据和检索片段可以双向跳转。已有 PostgreSQL 快照可执行 `govanswer rag-link` 并重启服务，无需重新采集或导入。

展开 **检索测试**，选择地区和事项，用同一个问题对比混合检索、仅 BM25 和仅向量。点击结果可查看对应原文。切换模式只影响本次测试。完整快照可运行[检索回放](docs/usage.md#三种检索模式对照)。

### 启用 PostgreSQL 与混合检索

在仓库根目录、已激活的虚拟环境中执行。下例用 Docker Compose 和仓库公开快照初始化新库。已有完整导出时，把导入路径换成 `var/foshan/export`。每次导入会替换当前 RAG 快照。

```bash
python -m pip install -e '.[postgres,vector]'
mkdir -p var
test -e var/rag_password || (umask 077 && openssl rand -hex 32 > var/rag_password)
docker compose up -d --wait rag
govanswer rag-model
govanswer rag-import --vectors --foshan-export data/foshan/stage1/20261228
govanswer serve --port 8011
```

旧版 Compose 用户先备份数据库并确认有完整导出。新版使用独立的 `rag_vector_data` 卷，旧卷保留。向量模型只需下载一次。纯 BM25 模式只安装 `.[postgres]`，跳过 `rag-model` 并去掉 `--vectors`。重新导入时不带该参数会清除旧向量。

打开 [图谱](http://127.0.0.1:8011/admin#kg) 或 [检索资料](http://127.0.0.1:8011/admin#rag)。新采集的资料需再次导入。未配置 PostgreSQL 时，网页保留文件检索和图谱浏览。详见[连接与更新说明](docs/usage.md#后台知识库)。

## 模块与分工

| 负责人 | 源码目录 | 主要职责 |
| --- | --- | --- |
| 王毅 | [`interpretation/`](src/govanswer/interpretation) | 事项识别、事实抽取、更正和查询改写 |
| 刘俊杰 | [`retrieval/`](src/govanswer/retrieval) | 结构化切分、BM25 与向量混合检索和按版本行号取证 |
| 范彬 | [`kg/`](src/govanswer/kg) | 图谱构建、条件判断、材料规则和证据定位 |
| 林楷川 | [`app/`](src/govanswer/app) | 会话编排、ReAct、网页和管理后台 |

CLI 位于 `src/govanswer/cli.py`，模块共用数据类型位于 `src/govanswer/contracts.py`。团队共用 [数据和人工评测集](data/foshan/README.md)，采集工具位于 [`collection/`](src/govanswer/collection)，检索基准位于 [`experiments/week1_retrieval/`](experiments/week1_retrieval)。

## 开发与评测

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
PYTHONPATH=src python3 scripts/foshan_eval.py --replay
```

已配置在线模型和完整本地导出时，可运行以下命令复测四组多轮对话。脚本使用独立的内存数据库，不写入日常聊天记录。调用会产生实际 API 用量。

```bash
PYTHONPATH=src python3 scripts/dialogue_eval.py --online --data-dir var
```

- [模块接口与字段约定](docs/integration-contract-v1.md)
- [图谱构建与评测](docs/kg.md)
- [检索实验与复现步骤](experiments/week1_retrieval/README.md)
- [佛山数据采集](docs/foshan-collection.md)
- [贡献与 PR 审核流程](CONTRIBUTING.md)

## 许可证

代码采用 [MIT License](LICENSE)。指南来源和数据使用说明见 [数据目录](data/foshan/README.md)。
