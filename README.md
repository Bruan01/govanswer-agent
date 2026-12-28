# GovAnswer Agent

面向政务服务的中文问答智能体。检索办事资料，返回带来源的回答；可选接入兼容 Chat Completions 的大语言模型。

## 快速开始

需要 Python 3.9 或以上版本。

```bash
git clone https://github.com/Bruan01/govanswer-agent.git
cd govanswer-agent
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
govanswer ask "居住登记需要什么材料？" --region 示例市
```

默认使用虚构的演示资料，不能作为真实办事依据。离线模式直接返回检索到的资料和来源。

## 三水区多轮演示

在项目根目录运行，无需安装第三方依赖或配置模型密钥。

```bash
PYTHONPATH=src python3 -m govanswer.cli chat
```

安装项目后也可以运行 `govanswer chat`。输入 `/reset` 开始新会话，输入 `/exit` 退出。启动后的同一个会话可以这样问：

1. 最近没工作了，能领失业保险金吗？
2. 合同到期了，单位不续签。我已经办了失业登记，也在找工作。
3. 累计交了一年半。
4. 更正一下，我累计只交了十个月。
5. 孩子刚出生，第一次办出生医学证明要准备什么？
6. 在三水有助产资质的医院出生，孩子妈妈自己去，父母信息都有。
7. 改成让孩子姨妈代领。
8. 回到失业保险金。

第 2 轮后只追问缴费。第 4 轮重新判断并询问剩余领取期限。第 7 轮增加委托材料。第 8 轮恢复失业金的事实和待确认条件。回复显示指南编号、版本、行号和链接。内置指南固定为 FS-001 版本 50、FS-002 版本 13，规则和口语解析只覆盖这两个事项的联调场景。

学习主流程时，使用解释模式查看每轮为什么追问或停止，以及当前保留的事实：

```bash
PYTHONPATH=src python3 -m govanswer.cli chat --explain
```

主流程区分缺少用户事实、缺少原文证据和规则覆盖不足。只有依据已取回的关键条件才进入追问；用户表示暂时不清楚上轮所问条件时，保留未知状态并停止重复追问。问办理方式不要求先补齐资格事实；用户更正条件后重新判定。`chat --json` 增加 `decision` 字段，记录判断类型、关键缺项、缺失原文位置及知识缺口；与 `--explain` 合用时仍只输出 JSON。

这里的证据检查验证事项、版本和原文位置覆盖，规则结论是否准确仍需按指南核验。三位同学的实现继续通过下列接口替换，当前使用本地占位实现。

### 替换三位同学的接口

`src/govanswer/pilot.py` 的 `create_pilot_workflow` 组装三个本地占位实现。可用相同接口传入真实模块。

| 模块 | 占位实现 | 约定 |
| --- | --- | --- |
| 王毅 · 问题理解 | `interpret_turn` | 接收本轮原话及当前事项和待确认字段。返回候选事项、咨询目标、本轮事实及改写文本。事实更新值为 `None` 时清除该字段，未返回的字段继续沿用。 |
| 范彬 · 规则查询 | `evaluate_case` | 接收当前事项、咨询目标和已知事实。返回有原文定位的断言、当前关键缺项或待核实原因。 |
| 刘俊杰 · 证据检索 | `PilotEvidence` | 接收已确认事项、版本、改写文本及需查证的行范围。占位实现按快照取原文。适配真实检索时保证返回片段映射到对应的行范围。 |

交互入口和自动验证共用 `Workflow.handle_turn`。脚本可以用 `chat --json` 从标准输入读取逐行用户消息，每轮输出回复、状态和引用。运行回归测试：

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## 接入大模型

设置模型服务地址和密钥，模型名称由服务商提供。使用本地模型时，按服务要求设置地址和密钥。

```bash
export GOVANSWER_BASE_URL="https://api.openai.com/v1"
export GOVANSWER_API_KEY="你的密钥"
govanswer --model "你的模型名称" ask "居住登记需要什么材料？" --region 示例市
```

启用模型后，问题和检索到的资料会发送至所配置的服务。生成失败或回答缺少有效来源编号时，返回检索原文，`mode` 为 `extractive_fallback`。来源编号检查不保证每句话均被证据支持。

## HTTP 接口

### 聊天网页

```bash
PYTHONPATH=src python3 -m govanswer.cli serve --port 8000
```

打开 [http://127.0.0.1:8000](http://127.0.0.1:8000)。网页提供侧栏会话列表、新建/切换/删除对话、连续追问、指南原文弹窗、复制回答，以及可展开的本轮判断和已知事实。支持手机窄屏，Enter 发送、Shift+Enter 换行，中文输入法选词时不会提前发送；Cmd/Ctrl+K 新建对话。

网页使用打包的 FS-001 v50、FS-002 v13 和可替换的本地占位工具。未启用 API 时继续使用本地工作流；在管理后台配置并启用后，使用模型驱动的 ReAct 循环。`--model` 和 `--knowledge` 仍作用于原来的单轮 `/ask`，网页使用后台的独立 API 配置。后续可通过 `create_server(..., workflow=...)` 注入接入真实模块的工作流，网页无需修改。

会话和每轮结果保存在服务端 SQLite，默认路径为 `var/govanswer.sqlite3`。目录已从 Git 排除，文件权限为 `0600`。浏览器使用 HttpOnly 访客 Cookie 区分会话归属，刷新、关闭后重新打开以及服务重启后均可恢复已保存记录。旧版已完成对话可补录到后台并标为“历史导入”，单次导入上限为 8 MiB。同步失败时保留当前标签页中的旧记录，并可重试同步。

网页每轮提交 `conversation_id`、从 1 开始的 `turn` 和本轮 `message`，服务端从 SQLite 恢复上下文。同一会话、同一轮序号和相同问题的重试可返回已保存结果。其他标签页先提交时，页面同步最新记录，并保留本轮问题供确认后重试。接口仍接受下方示例的 `messages` 历史数组。每个会话最多 100 轮，每轮最多 1000 字，请求体上限 128 KiB。页面删除会话会将其从访客列表隐藏，管理后台保留记录。当前工具全部只读。接入提交申请等有副作用的工具时仍需增加对应业务的幂等控制。

多轮请求示例：

```bash
curl http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":["最近没工作了，能领失业保险金吗？","合同到期，单位不续签。我已办了失业登记，也在找工作。"]}'
```

响应包括 `action`、`reply`、当前 `case`、`sources` 和 `decision`。客户端只显示公开业务判断；原文内容与用户消息按纯文本渲染。页面与接口同源提供，不开放跨站调用。

### 管理后台与硅基流动 API

打开 [http://127.0.0.1:8000/admin](http://127.0.0.1:8000/admin)，首次设置至少 10 字符的管理员密码。登录会话为 HttpOnly、SameSite=Strict Cookie，12 小时到期；重启服务后重新登录。管理密码使用带随机盐的 PBKDF2-HMAC-SHA256 保存，不保存原始密码。

- **会话记录**：查看所有访客的会话，按标题、问题或回答搜索；可查看用户已删除记录。详情包含逐轮消息、当前事实、规则判断、原文证据、实际工具调用及观察结果、处理耗时和 API Token 用量。
- **模型与 API**：预置硅基流动中国站 `https://api.siliconflow.cn/v1`，可切换官方国际站；填写 Key 后获取聊天模型列表，选择完整模型 ID，保存并测试连接。模型名以账号实时可用列表为准。
- **密钥处理**：Key 仅由后端保存和使用；管理查询只返回 `key_configured`，不返回原始 Key。留空保留旧 Key；更换 Key 后重新测试。可清除 Key 并关闭模型调度。不要将 `var/` 或数据库上传到 Git。
- **配置范围**：可设置启用状态、模型、Temperature、最大输出 Token、请求超时及每轮步骤上限。保存不代表测试通过；连接测试是一条普通模型请求，是否支持工具调用仍以实际 ReAct 轨迹为准。

官方协议依据：[Chat Completions](https://docs.siliconflow.cn/docs/api/chat-completions-post)、[聊天模型列表](https://docs.siliconflow.cn/docs/api/models-get)。调用使用 Bearer 鉴权，服务端执行 `POST /chat/completions`；工具以 `tools` 和 `tool_choice=auto` 提供。未填 Key 时不进行远程模型调用。可使用 `serve --data-dir /你的目录` 指定保存位置。

### ReAct 执行与实时轨迹

`react_agent.py` 在每轮中向模型提供三项工具，由模型返回 `tool_calls` 选择下一步；工具结果作为 `role=tool` 返回给模型，直到模型回答或达到步骤/调用上限：

| 工具 | 当前实现 | 后续替换位置 |
| --- | --- | --- |
| `understand_question` | 本地口语解析、事实合并、更正和事项消歧 | 王毅的问题理解接口 |
| `evaluate_case` | 两事项 Python 条件/材料规则 | 范彬的 KG 与规则接口 |
| `retrieve_evidence` | 按事项、版本、行范围读取原文 | 刘俊杰的检索/取证接口 |

三项工具都标为占位实现。模型选择工具，程序执行调用并记录实际结果。程序根据有原文依据的规则结论生成答复、关键追问与引用，模型的自由文本不会成为用户答复。如果模型跳过必要工具、API 出错或超过步数，系统保留已发生的轨迹并回退到本地流程。工具已经执行但找不到对应原文时，系统会提示依据待核对。

前端通过 `POST /api/chat` 的 `stream=true` 接收 SSE 事件：`model_start`、`tool_start`、`tool_end`、`fallback`、`result`、`error`。实时显示正在调用的工具和返回状态，完成后可展开结果；不显示或保存模型的 `reasoning_content`。工具参数由当前会话提供，首版工具入参为空对象。API 用量来自接口实际返回，未返回时不估造。

已通过本地协议桩验证工具循环、SSE 与管理功能；真实硅基流动的鉴权、模型权限、工具调用兼容性和延迟，需要填写实际 Key 后验证。

### 原有单轮接口

```bash
govanswer serve --port 8000
```

```bash
curl http://127.0.0.1:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"居住登记需要什么材料？","region":"示例市","top_k":3}'
```

`GET /health` 返回服务状态。 `POST /ask` 接受 `question`、可选的 `region` 和 `top_k`（1 至 10）。响应包含 `answer`、`sources` 和 `mode`。无匹配时返回 `no_match`。启动时加全局参数 `--model` 可启用模型。

## 使用自己的知识库

以 UTF-8 JSONL 保存资料，每行一个对象。必填字段为 `id`、`title`、`text`；可选字段为 `region`、`url`、`updated`、`demo`。编号只能包含英文字母、数字、下划线和连字符，且须唯一。网址如填写，须为 HTTPS。建议记录官方原文链接、适用地区和更新日期。

```json
{"id":"guide-001","title":"事项名称","text":"官方办事指南正文","region":"某市","url":"https://example.org/guide","updated":"2026-01-01","demo":false}
```

```bash
govanswer --knowledge ./knowledge.jsonl ask "事项名称" --region 某市
govanswer --knowledge ./knowledge.jsonl --model "你的模型名称" serve
```

按地区检索时仅匹配该地区和标为“全国”的资料；未指定地区时检索全部资料。请先核对资料的适用范围和时效。示例网址仅展示字段格式。

## 工作方式

1. 加载 JSONL，检查编号和字段。
2. 用中文二字片段和英文词建立 BM25 词项索引。
3. 按相关度检索资料，可选按地区筛选。
4. 返回原文摘录，或由模型依据资料生成带编号的回答。

当前检索依赖词面匹配，可能漏掉同义表达或召回无关资料。服务默认监听本机，后台有管理员登录，访客按 Cookie 区分，记录保存在本机；尚未实现面向公众的用户账号和完整访问控制。指南时效、地区冲突和回答依据仍需业务评估。

## 政务知识图谱（12 份指南）

`src/govanswer/data/kg/source/` 内置 12 份三水区政务办事指南 JSON（FS-001 ~ FS-012）。构建脚本会解析出实体、条件与关系，并为**每条实体/关系保留原文依据**（指南编号、版本、JSON 字段路径、原文引文），构建时自动校验引文确实存在于源字段中。

```bash
# 重新构建（默认读内置 source，写到包内 data/kg）
govanswer kg build
# 也可以指定外部目录（会把 12 个 JSON 复制到输出目录的 source/ 以便复现）
govanswer kg build --source "E:\study\政务模型\foshan-week1\source\json"

govanswer kg list                      # 12 个事项
govanswer kg facts FS-001              # 该事项可输入的事实字段
govanswer kg show FS-001               # 事项、条件、材料、事实
govanswer kg query FS-001 --facts-file examples/kg/fs001_complete.json
govanswer kg diff FS-001 --before-file examples/kg/fs001_complete.json \
  --change-file examples/kg/fs001_change_delegate.json

govanswer kg viz --out viz             # 12 个事项分面 SVG + viz/index.html
govanswer kg eval --out reports        # 金标测试案例对比实验 -> reports/comparison.md
```

说明：

- **实体类型**：`Matter` 事项、`Department` 部门、`Material` 材料、`Condition` 条件（`eligibility` 资格条件 / `notice` 提示 / `material_trigger` 材料触发条件）、`Fact` 用户事实字段、`Channel` 办理方式、`LegalBasis` 法律依据。
- **关系类型**：`REQUIRES_MATERIAL`、`REQUIRES_CONDITION`、`TRIGGERS_MATERIAL`、`USES_FACT`、`HANDLED_BY`、`AVAILABLE_VIA`、`HAS_LEGAL_BASIS` 等。
- **条件判断采用三值逻辑**：满足 / 不满足 / **待确认**（事实未知），不会把“不知道”当成“否”；材料状态为 **确定需要 / 待确认 / 不需要**。
- **材料增减**：`diff` 在修改一个或多个事实后重新求值，返回 `added`（新确定需要）、`removed`（确定不再需要）、`pending`（原本必需、现在待确认）、`status_changed`（含原因），并给出条件状态变化。
- 规则位置：`src/govanswer/kg/rules.py`；图谱数据：`src/govanswer/data/kg/{entities,relations}.jsonl`、`summary.json`、`schema.json`。
- Windows PowerShell 下建议用 `--facts-file` / `--change-file`，避免 `--facts` 里的双引号被命令行转义。

### 可视化（按事项分面）

`govanswer kg viz --out viz` 生成 12 张静态 SVG（`viz/matter-FS-001.svg` …）与入口页 `viz/index.html`（下拉切换事项）。图中四层布局：

```
Matter ──→ Condition ──→ Fact
   └────────→ Material ←── Condition(material_trigger)
```

- 蓝色=资格条件、青色=提示条件、橙色=材料触发条件；
- 绿色=必要材料、灰色=非必要材料、紫色=容缺后补材料；浅灰=事实字段；
- 实线：事项→条件；细灰线：条件→事实；橙线：触发条件→材料；虚线：事项→材料；
- 节点带 `<title>`，浏览器中悬停可看完整名称/字段。

### 对比实验（30 个金标案例 + 14 个对比对）

`govanswer kg eval --out reports` 读取 `src/govanswer/data/kg/eval_cases.json`（30 个完整事实场景，覆盖 12 个事项；14 个“只改一个事实”的对比对），比较：

| 方法 | 说明 |
| --- | --- |
| 原文直取（全部材料） | 不区分事实，直接返回该事项全部材料 |
| 原文直取（仅必要材料） | 只取原文 `IS_NEED_TEXT == 必要` 的材料，不做条件推理 |
| 图谱推理 | 按用户事实三值求值，仅 `status == required` 计入 |

产物：`reports/comparison.md`（报告，含 §6“对比分析与讨论”，约 1–2 页）、`comparison.csv`（案例级）、`comparison_pairs.csv`（对比对级）、`test_cases.md` / `test_cases.csv` / `test_pairs.csv`（测试案例）、`eval_cases.json`（金标副本）。

当前回归集的材料 micro F1 分别为 0.725、0.818 和 1.000。两种静态基线各匹配 1/14 个材料变更对，图谱匹配 14/14。规则与金标同源，独立准确率仍需验证。详见 [对比报告](reports/comparison.md)。

**完整交付清单、每份文件的位置与需求对照见 [reports/交付物报告.md](reports/交付物报告.md)。**

## 目录

```text
src/govanswer/
  agent.py          问答与模型接入
  knowledge.py      知识库加载与检索
  cli.py            命令行与 HTTP 服务
  kg/               政务知识图谱：构建、查询、条件判断
    build.py        12 份指南 JSON → 实体/关系（含原文依据校验）
    rules.py        事实、条件与材料触发规则
    query.py        三值条件求值、材料推导、diff
    compare.py      金标案例对比实验（原文直取 vs 图谱推理）
    viz.py          按事项分面 SVG 关系图
    cli.py          kg 子命令
  data/demo.jsonl   虚构演示资料
  data/kg/          图谱数据、schema、summary、eval_cases 与 source/
viz/                生成的 12 张 SVG + index.html
reports/            对比实验报告、CSV、测试案例
examples/kg/        示例事实 JSON
tests/              单元测试（35 个）
```

## 佛山数据采集与模块评测

[团队数据目录](data/foshan/README.md)提供首批 958 条记录的来源索引、来源关联表和四个模块的测试输入与人工复核表。查看[两站采集与断点续爬说明](docs/foshan-collection.md)。从仓库根目录运行以下命令。

```bash
# 离线校验标注与回放，不访问政府网站
PYTHONPATH=src python3 scripts/foshan_eval.py --replay
# 按需联网采集，断点保存在 var/foshan/，独立于在线问答
PYTHONPATH=src python3 -m govanswer.collection --limit 1000
```

## 参与贡献

欢迎提交 Issue 或 Pull Request，改进检索、资料更新机制和回答评估。提交资料前请确认其授权和来源，避免上传个人信息或密钥。

## 许可证

本项目采用 [MIT License](LICENSE)。
