# 使用指南

[返回项目首页](../README.md)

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

网页默认使用模型驱动的 ReAct 循环。在管理后台保存 API Key 和模型即可使用。配置缺失或调用失败时，本轮回退到本地流程。三水区可对照图谱字段与检索资料，两项试点另有固定版本的个人规则。其他地区只使用本区资料。`--model` 和 `--knowledge` 仍作用于原来的单轮 `/ask`，网页使用后台的独立 API 配置。可通过 `create_server(..., workflow=...)` 注入工作流。

会话和每轮结果保存在服务端 SQLite，默认路径为 `var/govanswer.sqlite3`。目录已从 Git 排除，文件权限为 `0600`。浏览器使用 HttpOnly 访客 Cookie 区分会话归属，刷新、关闭后重新打开以及服务重启后均可恢复已保存记录。旧版已完成对话可补录到后台并标为“历史导入”，单次导入上限为 8 MiB。同步失败时保留当前标签页中的旧记录，并可重试同步。

网页每轮提交 `conversation_id`、从 1 开始的 `turn` 和本轮 `message`，服务端从 SQLite 恢复上下文。同一会话、同一轮序号和相同问题的重试可返回已保存结果。其他标签页先提交时，页面同步最新记录，并保留本轮问题供确认后重试。接口仍接受下方示例的 `messages` 历史数组。每个会话最多 100 轮，每轮最多 1000 字，请求体上限 128 KiB。页面删除会话会将其从访客列表隐藏，管理后台保留记录。当前工具全部只读。接入提交申请等有副作用的工具时仍需增加对应业务的幂等控制。

多轮请求示例：

```bash
curl http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"messages":["最近没工作了，能领失业保险金吗？","合同到期，单位不续签。我已办了失业登记，也在找工作。"]}'
```

响应包括 `action`、`reply`、当前 `case`、`sources` 和 `decision`。客户端只显示公开业务判断；原文内容与用户消息按纯文本渲染。页面与接口同源提供，不开放跨站调用。

### 按需核对资格

开放检索选中带事项标识的受理条件后，网页在用户询问资格时才生成逻辑树。只问单项时可在规划中给出用户原话中的 `focus`，能独立定位时只处理该段。若条款包含例外或多种可能范围，保留上下文。查地点、费用和材料无需生成树。两项原有试点的专用判断保持独立。

同一 SQLite 库的 `policy_trees` 表只保存摘要键、经校验的原文表达式和生成时间。键覆盖事项、地区、来源、版本、正文、片段、模型及解析格式。任一变化都会重新生成，旧条目不再匹配。并发首次查询在同一进程内合并。缓存命中仍需对照个人陈述重新判断。会话内保留最近 16 轮相关自述，换人、换事项时应开启独立核对。不同申请人可分别新建会话。

`/api/chat` 的可选字段 `eligibility` 逐条返回引用编号、缓存状态、核对范围、各条件状态及影响结论的未知条件。模型只负责抽取与匹配，程序按全部满足或任选其一计算。匹配必须能回指用户原话。结果限于本次选中的条款。不能从局部片段推导整个事项资格。若逻辑结构、引文或来源校验失败，保留之前的原文答复，并可通过 `eligibility_fallback` 查看原因。

```bash
PYTHONPATH=src python -m unittest discover -s tests -p test_eligibility.py
PYTHONPATH=src python scripts/discovery_eval.py --online --group 补贴
```

第二条命令使用后台模型和本机 PostgreSQL，通过临时 HTTP 服务进行两轮回放并检查缓存命中，会产生模型用量。

### 管理后台与硅基流动 API

打开 [http://127.0.0.1:8000/admin](http://127.0.0.1:8000/admin)，首次设置至少 10 字符的管理员密码。登录会话为 HttpOnly、SameSite=Strict Cookie，12 小时到期；重启服务后重新登录。管理密码使用带随机盐的 PBKDF2-HMAC-SHA256 保存，不保存原始密码。

- **会话记录**：查看所有访客的会话，按标题、问题或回答搜索；可查看用户已删除记录。详情包含逐轮消息、当前事实、规则判断、原文证据、实际工具调用及观察结果、处理耗时和 API Token 用量。
- **模型与 API**：预置硅基流动中国站 `https://api.siliconflow.cn/v1`，可切换官方国际站；填写 Key 后获取聊天模型列表，选择完整模型 ID，保存并测试连接。模型名以账号实时可用列表为准。
- **密钥处理**：Key 和模型保存在服务器的 SQLite 设置表。服务重启并使用同一数据目录后会自动读取。管理查询只返回 `key_configured`；Key 输入框留空时保留已有密钥，也可以由管理员更换或清除。
- **配置范围**：可设置模型、Temperature、最大输出 Token、请求超时及每轮步骤上限。保存不代表测试通过；连接测试是一条普通模型请求，是否支持工具调用仍以实际 ReAct 轨迹为准。

官方协议依据：[Chat Completions](https://docs.siliconflow.cn/docs/api/chat-completions-post)、[聊天模型列表](https://docs.siliconflow.cn/docs/api/models-get)。调用使用 Bearer 鉴权，服务端执行 `POST /chat/completions`；工具以 `tools` 和 `tool_choice=auto` 提供。未填 Key 时不进行远程模型调用。可使用 `serve --data-dir /你的目录` 指定保存位置。

### ReAct 执行与实时轨迹

网页端每轮从 SQLite 恢复本次会话的地区、当前申请人、已确认事实、待回答的问题和最近展示的事项顺序。配置在线模型后，服务会发送本轮问题、这份上下文和最近五轮问答（每条历史回答最多 1200 字）。历史导入的回答不进入模型上下文。不同会话之间不共享记忆。

模型可直接回应问候、身份、对话回顾和模糊意图。涉及具体业务时，模型可补全指代、改写检索问题并请求以下工具。每步只允许一个请求。

| 模型请求 | 服务端处理 |
| --- | --- |
| `list_services` | 读取该区的实际目录。模型选择举例顺序，程序校验事项编号并填入准确总数、名称。 |
| `check_case` | 按用户原话核对事项和事实，三水试点依次执行图谱判定和指定版本原文核验。 |
| `search_foshan` | 按事项和地区检索本地参考资料。模型依据当轮资料组织答复并标注引用。 |

### KG 与 RAG 双路选答

网页服务先确定本轮事项、地区和申请人。对三水区的办事查询，图谱按事项读取条件、材料、时限等字段，RAG 独立使用 BM25 和向量查找同地区同事项的参考片段。两路互不依赖排名。其他地区只取对应地区的 RAG 资料。问候、服务目录和待消歧问题不强行查询两路。

两路均有可用证据时，模型在同一次选答请求中比较问题相关性、地区、版本、适用场景和证据完整性。图谱依据使用 K 编号，检索片段使用 R 编号。普通咨询可选择 KG、RAG 或两路合用。个人资格和条件材料核验保留程序核验过的结论及追问，模型可选补充依据。资料冲突或不足时显示待核实。只取到一路时标明单路，模型未完成选择时标明本地核验。

答复下方的「答复依据」直接展示选中的原文字段或片段。点击正文中的 E 编号可以查看版本、地区、行号或图谱节点和官方链接。其他候选在折叠区中，两个通道选中同一指南链接会标注同源。模型只返回引用编号和受约束的摘要，原文由服务端从实际召回结果读取。

`POST /api/chat` 的 `comparison` 包含 `choice`、`by`、`reason`、`counts`、`selected` 和 `alternatives`。选中编号依次对应 `sources` 和前端 E1、E2 等编号。`generation.rendering=selected` 表示选答结构通过校验。未使用双路选择的历史会话仍可按原有来源编号打开原文。

事项编号、咨询目标和改写后的问题是模型建议。模型的改写不写入申请人的事实，资格和条件材料仍由规则判断。程序保留图谱核验的结论、追问与来源，允许模型补充简短的上下文衔接。参考资料摘要会检查引用编号、数字和区划等，但这些检查不能证明每个语义细节都符合原文。依据缺失时保留待核对状态。

在 `POST /api/chat` 传入 `stream=true` 可以接收 `model_start`、`tool_start`、`tool_end`、`fallback`、`result`、`error` 事件。轨迹记录实际执行的本地步骤和模型请求名称，不保存模型的内部推理。一次 `check_case` 可触发多个本地步骤，工具轨迹条数与模型请求次数可能不同。

- `generation.route` 表示模型选择的处理方式，直接交流为 `conversation`。
- `generation.rendering` 为 `model` 表示使用了模型文字。为 `verified` 表示直接显示规则结果、目录或摘录，例如模型引用校验失败时。
- `generation.mode` 为 `fallback` 表示模型未完成本轮。优先保留已取得的核验结果，否则执行离线流程。

可在同一会话先问“我在南海区，举三个能查的事项”，插问“你是谁”，再问“第二个怎么办”。核对第三轮的地区、事项和来源是否与第一轮展示的顺序一致。另开对话应当没有前一会话的地区和事项。

### 用后台模型复测多轮对话

在项目根目录执行以下命令。需要已保存的模型配置和本地佛山资料，会产生实际 API 用量。脚本只读打开设置库，在独立内存数据库里通过 HTTP 复测四组模拟咨询。每行输出一轮结果，包含地区、事项、引用范围、耗时与回退状态，供人工复核。可追加 `--group 更正与插话` 只跑一组。

```bash
PYTHONPATH=src python scripts/dialogue_eval.py --online --data-dir var
```

## 后台知识库

管理员登录后可打开 `/admin#kg` 和 `/admin#rag`。所有数据接口都校验管理员会话。

- **KG** 读取程序内置的知识图谱，节点列表每页 10 项。点击节点后每次展示最多 6 条相邻关系，箭头表示关系方向。选择关系类型可单独查看所需材料或受理条件。点击相邻节点继续探索，用「返回」回到原来的关系页。下方可逐条核对证据、指南版本和字段。更新图谱后需重启服务。
- **RAG** 从 PostgreSQL 读取办事指南、申请材料、知识条目、官方问答。默认每页 20 条，按来源 ID 使用游标翻页。只有「参与检索」的记录进入 BM25 索引。详情展示官方链接、分类字段、片段及每页最多 1,200 字的来源正文。仅有元数据的记录保留可用字段。

### 图谱与检索片段的证据关联

- 通过 `rag-import` 导入时自动建立关联。已有 PostgreSQL 快照可以直接运行 `govanswer rag-link` 并重启网页服务，只重建关联表和更新统计。图谱或固定指南更新后，旧关联会失效，需重新执行此命令。
- 在图谱搜索 `COND-FS-001-C2`，从「关联检索片段」打开三水区失业保险金申领指南。也可在 RAG 详情点击关联节点，回到对应的图谱依据页。聊天中点击来源，展开「查看图谱与检索片段关联」即可核对节点和片段编号。
- 关联需要地区、事项编码、版本、官方链接和原文一致。材料按名称和原文核对，采集数据的排序可以与图谱不同。系统只关联唯一匹配的在用片段，缺失、歧义或版本不一致时保留原有依据。检索排名不参与资格判断。
- 一条指南原文可能对应多个条件。回答按本轮条件或材料筛选节点，后台则显示片段的全部关联。离职原因尚不明确时会进一步澄清，仍不清楚时保留未知状态。

### 导入与更新

从仓库根目录执行。先按[采集说明](foshan-collection.md)生成完整导出。只有公开快照时，可以把下方路径改为 `data/foshan/stage1/20261228`。两种快照均有 958 条来源，分别有 741 和 180 条可检索。

```bash
python -m pip install -e '.[postgres,vector]'
mkdir -p var
test -e var/rag_password || (umask 077 && openssl rand -hex 32 > var/rag_password)
docker compose up -d --wait rag
govanswer rag-model
govanswer rag-import --vectors --foshan-export var/foshan/export
govanswer serve --port 8011
```

- Compose 将 PostgreSQL 16 绑定在 `127.0.0.1:55432`，数据保存在命名卷。保留初始化时生成的 `var/rag_password`，不要提交至 Git。会话、管理密码哈希与模型设置继续使用 SQLite。
- 外部数据库可设置环境变量 `GOVANSWER_RAG_DSN`，其优先级高于数据目录中的 `rag_password`。导入需要在目标库中创建 `govanswer` 模式和表，并安装或预先启用 `pg_trgm`。服务查询通过只读连接池执行。
- 每次执行 `rag-import` 都在事务中替换该模式的来源、片段、词项权重和统计数据。请在采集结束后导入。文件不全或统计与导出清单不符时导入失败并回滚。导入成功后刷新页面，后续检索读取新快照。
- 启动时检测到数据库配置会优先使用 PostgreSQL。若启动失败，请检查服务、连接和导入状态。显式传入 `serve --foshan-export 路径` 可强制使用文件模式，此时后台只开放 KG 浏览。
- 本机测试可执行 `GOVANSWER_TEST_POSTGRES=1 PYTHONPATH=src python -m unittest discover -s tests`。测试账户需要建库权限，测试结束后会删除其创建的随机名称测试库。

### 向量检索与旧库升级

- 新版 Compose 使用 `pgvector/pgvector:pg16` 和独立卷 `rag_vector_data`。旧版 `rag_data` 不会自动迁移。升级前备份旧库、保留密码文件并检查完整导出，再按上方步骤重新建库。回退时用旧版 Compose 和原卷启动。外部 PostgreSQL 须安装 pgvector，并允许创建 `vector` 扩展或预先启用。
- `rag-model` 从 Hugging Face 下载固定版本的 Xenova/bge-small-zh-v1.5 量化 ONNX 文件和分词器，校验 SHA-256 后放入 `var/models/`。本地 CPU 做批量编码和查询编码。查询服务启动时校验文件和索引版本，模型缺失时使用 BM25。模型恢复或索引模式改变后重启网页服务。纯 BM25 导入可以只安装 `.[postgres]`，跳过模型下载和 `--vectors`。重新导入会替换全部索引，未传 `--vectors` 时清除旧向量。
- 指南分离受理条件、流程、时限与收费，跳过待核对的流程模板。材料逐项保存，短问答保留问答对，文章按章节和情形分组。长文优先在约 400 字内按换行、句末和分句标点切分，连续无标点才按长度截断。短于等于 460 字的条件段保留完整。标题和小节参与检索，引用正文只用来源文本。导出正文的行号与试点固定版指南行号分别记录。
- 按地区和事项限制候选后，BM25 与 pgvector 精确余弦检索各取最多 12 个片段。向量通道当前保留相似度至少 0.5 的结果。已选地区在句首时从检索词中移除，仍作为数据库过滤条件。两路按名次从 1 开始，加权 RRF 分数为 `w1 / (1 + BM25 名次) + w2 / (1 + 向量名次)`，未召回项贡献 0。向量第一名来自官方问答时权重为 1 和 2，其他情况为 1.5 和 1。混合模式下，若查询扩展后有至少 6 个不同词项，向量没有命中且各片段最多只重合一个词项，则返回空结果。补发场景过滤后按来源和重复内容去重，最多返回 3 条。分数不代表资格概率。
- 完整本机导出有 741 条参考资料、1,517 个片段和同量 512 维向量。后台「检索测试」和网页使用同一检索器，测试框只输入非敏感样例。试点资格判定仍按图谱和固定原文执行。浏览器可直接打开[交互架构图](architecture.html)。
- 验证 pgvector 可运行 `GOVANSWER_TEST_POSTGRES=1 GOVANSWER_TEST_VECTOR=1 PYTHONPATH=src python -m unittest discover -s tests`。需预先下载模型并授予测试账户建库权限。

### 三种检索模式对照

在「知识库 → 检索资料 → 检索测试」中选择地区、事项和模式。混合模式融合关键词和语义排名。仅 BM25 不计算查询向量，仅向量不查词项表。模型未启用时只显示 BM25。切换测试模式不会改变聊天设置。

本地建好完整向量库后运行以下命令。脚本只读数据库，不调用在线模型。

```bash
PYTHONPATH=src python scripts/hybrid_eval.py
```

[对照样例](../data/foshan/hybrid-probes.jsonl)固定了地区和事项，包含首批开发集的 12 道材料题、按不同地区 FAQ 改写的 24 道口语题、12 道带地区前缀的无关问题，以及完整导出中 5 个没有参考资料的地区和事项组合。候选来源仅供比对，不参与排序。脚本检查每次返回的地区、事项和可用状态。输出 `var/foshan/hybrid-predictions.jsonl` 记录三种模式的逐题来源、片段、排名和耗时。

正例按候选来源 ID 统计首位和前三命中，负例统计有返回的次数。候选来源未经双人复核，且样例参与了权重调整。这些指标只反映给定范围内的检索表现，不衡量路由、回答正确性或未见问题的泛化能力。更新快照后，如候选来源缺失或地区覆盖改变，先核对差异再更新样例。

## 接入佛山采集资料

文件模式下，从仓库根目录启动时，网页优先读取 `var/foshan/export/`。导出位于其他位置时使用：

```bash
govanswer serve --foshan-export /path/to/foshan/export
```

若只有仓库中的公开快照，网页可检索结构化材料，后台保留指南元数据。完整 FAQ 和文章正文来自本机采集导出。首批导出共 958 条，检索只使用标记为 `reference` 的 741 条，按确认的事项与市本级或五区筛选。可以先补充办理地区，系统会在当前会话里记住它。询问可查事项时，会按已确认地区展示范围。地区缺失且要查具体事项时，系统先确认地区。返回资料的标题、地区与官方链接供核对。文件模式下，重启服务会重新读取本地导出。

`search_foshan` 为参考资料检索。三水试点的资格和条件判断继续使用图谱规则。配置在线 ReAct 后，工具返回的参考摘录会随本轮请求发送给已配置的模型服务。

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

当前回归集的材料 micro F1 分别为 0.725、0.818 和 1.000。两种静态基线各匹配 1/14 个材料变更对，图谱匹配 14/14。规则与金标同源，独立准确率仍需验证。详见 [对比报告](../reports/comparison.md)。

**完整交付清单、每份文件的位置与需求对照见 [reports/交付物报告.md](../reports/交付物报告.md)。**
