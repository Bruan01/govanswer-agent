# 第一阶段：分工调整与联调接口 v1

本文件是根据当前仓库制定的下一阶段接口约定，不表示这些新接口已经实现。现有 `Workflow` 与两事项 pilot 继续作为运行基线。首轮只联调 FS-001 v50、FS-002 v13；12 项扩展和个人方法对比在两项闭环之后开展。

## 1. 仓库现状：2026-12-24 本地核验

| 内容 | 当前状态 | 位置 |
| --- | --- | --- |
| 三水区 12 份指南 | 存在；可加载；24 份 PDF/JSON 的摘要与 manifest 一致 | `data/foshan-week1/` |
| 单轮检索回答 | 整条记录 BM25；可选模型生成；没有切分、向量检索或重排 | `src/govanswer/knowledge.py`、`agent.py` |
| 多轮工作流 | 有会话、事项/申请人隔离、更正、规则调用、证据过滤 | `src/govanswer/workflow.py` |
| 问题理解与规则 | 两事项的本地占位实现，规则写在 Python 内 | `src/govanswer/pilot.py` |
| 多轮证据获取 | 按事项、版本和指定行读取；不是按相关性召回 | `PilotEvidence` |
| 自动验证 | 当前 11 项 unittest 通过；不代表正式三组实验已完成 | `tests/test_pilot_workflow.py` |
| HTTP | `/ask` 走单轮 `GovAgent`；多轮目前通过 CLI `chat` | `src/govanswer/cli.py` |
| Git 交付 | `data/`、`docs/` 当前为未跟踪目录；打包的两项 pilot 已跟踪 | `git status --short` |

已复现的检索错例：现有 BM25 对“新生儿首次签发出生医学证明要哪些材料？”返回 FS-007、FS-002、FS-005。事项命中和证据片段命中需要分别评分。

现有 `Document` 加载器会丢掉指南的 `version`、`sections` 等额外字段。后续段落检索应保留这些元数据，不能直接把这个加载器当成完整证据建库模块。

## 2. 调整分工：先交付可调用模块，再做各人的对比实验

| 人员 | 系统职责 | 首轮交付 | 第二阶段保留的研究任务 |
| --- | --- | --- | --- |
| 林楷川 | 下游：状态、事实合并、事项消歧、追问选择、工具编排、回答与系统评测 | 共用字典/证据约定；两项联调入口；回放脚本 | 原话检索、改写、规则与澄清三组对比；之后评估 ReAct |
| 王毅 | 下游：识别事项候选、目标、原话事实及更正，生成检索改写 | `interpret_turn`；输入输出样例；问法及标注 | 两种问题处理方法；原话/改写检索对比 |
| 刘俊杰 | 上游：可重复建库、按问题检索、按证据定位取原文 | `retrieve_evidence`、`fetch_evidence`；索引构建命令 | 两种切分 × 两种检索；可选混合检索和重排 |
| 范彬 | 上游：Schema、KG、条件/材料规则、带出处的判定 | `evaluate_case`；图谱/规则数据；覆盖说明 | 直接列材料与条件判定对比 |

把原表最后一列的对应关系明确写成“协作联调人”，所有运行交付同时交给楷川；王毅和俊杰直接联调检索改写，范彬和俊杰直接对齐证据定位。避免沿四人顺序逐级转交。

### 三个容易重叠的职责

- 王毅识别“用户已明确说了什么、什么表达有歧义”，不负责枚举业务上所有缺失字段。改写文本不成为用户事实。
- 范彬判断“针对当前目标，哪些未知事实会影响结论/材料”，并说明依赖规则与依据；可附建议问句。
- 楷川从这些缺项里选本轮追问，结合已有状态避免重复，并决定继续查询、部分回答或结束。

材料变更首版采用“合并新事实 → 全量重新判定 → 按材料 ID 比较前后结果”。无需首轮就开发增量图推理和第二套材料差异状态。

## 3. 共用数据约定

### 事项、版本、目标

- 项目事项 ID：`FS-001`、`FS-002`；官方事项编码保留为来源元数据。
- 地区：`region_code="440607"`；展示名为佛山市三水区。
- 指南版本统一为字符串：FS-001 为 `"50"`，FS-002 为 `"13"`。
- 首轮知识快照约定名：`foshan-week1-20261221`，用于指向本批 manifest；这是新接口约定，当前运行代码尚无此字段。
- 首轮目标沿用运行代码：`eligibility`、`materials`、`method`、`location`；FS-002 的 `paternity` 为专项材料目标。无法确认目标时返回 `null`，由主流程澄清或继承当前目标。
- `subject_id` 是申请人的会话内标识；`application_actor` 是谁去办理。替母亲咨询不等于由自己代办。

### 事实字典

先从 `pilot.py` 的现有字段及枚举整理字段字典，再由三人联合核对。旧交接文档中的 `birth_region` 等描述名与运行代码的 `birth_in_guangdong` 等字段存在差别，接入前须一一映射。

每个字段至少定义：`name`、中文含义、类型/单位、可选枚举、适用事项、原文依据。例如 `insurance_months` 是非负整数月数，`has_remaining_benefit_period` 是布尔值。

v1 约定：事实集合中缺少字段表示未知；`false` 是明确否定；`unset` 操作表示撤回此前事实。禁止用字符串 `"unknown"` 混入布尔字段。现有 pilot 的 `facts[field]=None` 撤回约定由适配器转换。

### 共用证据定位

```json
{
  "source_id": "FS-001@50:L19-L19",
  "matter_id": "FS-001",
  "guide_version": "50",
  "section": "受理条件",
  "line_start": 19,
  "line_end": 19
}
```

行号对应 `guides.jsonl` 中 `text.splitlines()`，从 1 开始，包含首尾；与同批整理 Markdown 一致。`source_id` 按事项、版本、行范围生成，独立于切分方法；每个切片另有 `chunk_id`。一条规则依据跨多个不连续段落时，返回多个定位。

返回证据正文时同时带 `text`、官方 `url`、`region_code`。原文中的材料必要性、受理标准和填报须知必须保持关联。证据取回不等于已验证结论蕴含关系，仍需逐项检查。

## 4. 王毅：问题理解接口

建议 Python 入口：`interpret_turn(request: dict) -> dict`。先用本地函数联调，无需各自启动 HTTP 服务。

```json
{
  "api_version": "1",
  "text": "更正一下，我只交了十个月。",
  "context": {
    "matter_id": "FS-001",
    "subject_id": "self",
    "goal": "eligibility",
    "facts": {"insurance_months": 18},
    "pending_field": null
  }
}
```

期望返回结构示例：

```json
{
  "status": "ok",
  "matter_candidates": ["FS-001"],
  "goal": "eligibility",
  "subject_id": "self",
  "fact_updates": [
    {
      "field": "insurance_months",
      "op": "set",
      "value": 10,
      "is_correction": true,
      "quote": "更正一下，我只交了十个月。"
    }
  ],
  "rewritten_query": "失业保险金申领，累计缴费10个月的受理条件",
  "ambiguities": [],
  "cannot_confirm": false
}
```

约定：`context` 允许为空；没有新事实返回空更新；不明确的事实放 `ambiguities`，不自动覆盖。`op` 首轮仅支持 `set`、`unset`；`unset` 的 `value` 为 null。保留原话 `quote`，轮次由主流程补充。纯短答只能结合明确的待确认字段解释。候选事项不是已确认事项。`status` 取 `ok`、`no_match`、`error`；有歧义仍可为 `ok`，由 `ambiguities` 描述。

交付至少覆盖：明确事项、首次/补发歧义、短答、否定、更正、撤回、申请人与办理人区别、事项切换。问题数据应标注预期事项、目标、事实和原话证据。

## 5. 范彬：KG 与条件判定接口

建议入口：`evaluate_case(request: dict) -> dict`。

输入包含 `api_version`、`snapshot_id`、`matter_id`、`guide_version`、`region_code`、`goal`、`facts`。主流程传入已合并的当前事实，接口不保存聊天历史。

返回结构示例，以下仅展示“缴费分支”这一局部条件：

```json
{
  "status": "needs_facts",
  "matter_id": "FS-001",
  "guide_version": "50",
  "eligibility": "unknown",
  "conditions": [
    {"id": "contribution_condition", "state": "unknown"}
  ],
  "materials": [],
  "missing_facts": [
    {
      "field": "has_remaining_benefit_period",
      "affects": ["contribution_condition"],
      "reason": "累计缴费不足一年时，剩余领取期限可能改变这一条件的结果",
      "sources": [
        {
          "source_id": "FS-001@50:L19-L19",
          "matter_id": "FS-001",
          "guide_version": "50",
          "section": "受理条件",
          "line_start": 19,
          "line_end": 19
        }
      ]
    }
  ],
  "knowledge_gaps": []
}
```

约定：

- `status` 为 `ok`、`needs_facts`、`knowledge_gap`、`unsupported`、`error`；信息缺失和知识缺口同时存在时两数组都保留，`status` 优先为 `knowledge_gap`。
- `eligibility` 为 `met`、`not_met`、`unknown`、`not_applicable`；条件状态为 `met`、`not_met`、`unknown`。非资格咨询使用 `not_applicable`。
- 材料逐项返回 `id`、`name`、`state`（`required` / `not_required` / `pending`）、`rule_ids`、`sources`。空材料数组不代表已经给出完整材料清单。
- 条件逐项带 `rule_ids` 和 `sources`；上例省略非关键字段，仅演示缺项结构。
- `missing_facts` 仅列会影响当前目标的未知字段，按业务依赖顺序排序。逻辑上的 OR 分支已经成立时，另一分支不必继续追问；AND 分支明确不成立时，可先解释已确定结论。
- 用户事实未知、规则未建、原文没有交代、原文冲突分别说明。字段缺失不解释为 false，图中无边不解释为业务否定。
- 每个 `knowledge_gaps` 条目返回 `code`、`description`、已知来源。状态为 `error` 时返回机器可读 `error` 对象。
- 同输入同版本结果一致；不修改传入事实。首版完整重算即可。

交付除函数外，还需给图谱/规则数据、构建命令、字段字典、逐事项逐目标覆盖表，以及 AND/OR、未知、材料触发、例外、修改事实后的测试。覆盖表要区分“规则已验证”“仅有原文”“原文存在疑点”。

## 6. 刘俊杰：检索与原文取回接口

两个动作分别验收，便于区分召回效果与精确证据取回。

### 6.1 按问题检索

`retrieve_evidence(request: dict) -> dict`

输入：`api_version`、`snapshot_id`、`query`、`region_code`、`top_k`，以及可选 `matter_id`、`guide_version`、`sections`。未确认事项时可在本批 12 项中检索；事项确定后使用对应过滤条件。首轮 `top_k` 取 1 至 10。

输出：`status`、`hits`；每个 hit 有 `chunk_id`、`matter_id`、`guide_version`、`section`、`line_start`、`line_end`、`text`、`url`、`region_code`、`score`、`score_type`，以及对应共用证据定位。

`status` 为 `ok`、`no_match`、`error`。`hits` 按相关性排序；原始 score 不是正确率，不跨检索算法直接比较。条件过滤先于结果输出。一个片段跨不连续原文位置时应拆成多项，不能伪造连续行范围。

### 6.2 按定位取原文

`fetch_evidence(request: dict) -> dict`

输入：`api_version`、`snapshot_id`、`sources`（共用定位列表）。输出：`status`、`evidence`、`missing_sources`。

`status` 为 `ok`、`partial`、`no_match`、`error`。按指定版本与行范围逐项取回原文，不做相似度排序、不受 top_k 截断。缺失项返回原因；不以另一事项或另一版本静默替代。

现有 `PilotEvidence` 更接近这个能力，而非相关性检索。当前 `Workflow` 的单一证据回调，可先由适配器包装 `fetch_evidence`；通用查询再显式调用 `retrieve_evidence`。

交付还包括：可重复建库命令、依赖、两个接口的可执行示例、固定/结构切分配置、关键词/向量方法配置、查询集与原文定位金标、错误案例。首次签发 FS-002 与补发 FS-007 必须作为相邻事项测试。

## 7. 楷川先准备什么，三人才能开工

1. 将这份约定和数据清单交给三人，明确仅先做 FS-001/FS-002；原任务中的个人学习与对比实验保留在第二阶段。
2. 从运行代码整理首版事实字典，对齐旧文档中的不同字段名；每个字段由王毅与范彬共同确认。
3. 确认证据定位示例能被俊杰原样取回，再让范彬引用同一定位。
4. 自己写两项每项至少 5 个场景提纲，记录每轮事实、为什么追问、何时足够回答及原文依据；现有对话文件仅作为参考/回放素材，不认定为个人原创交付。
5. 提供空白验收模板：输入、预期事项、预期事实、预期条件/材料、预期证据、预期动作；预留独立的未参与调试案例。

三人每人第一批先交：可调用函数、依赖与运行命令、少量覆盖关键分支的输入输出、支持范围和失败状态。对比报告随后交。这样可以尽早发现字段、版本和引用不兼容。

## 8. 后续推进顺序与验收

| 阶段 | 实际操作 | 验收结果 |
| --- | --- | --- |
| 1：对齐 | 看懂仓库、确认字段/证据/接口 | 本文约定；下一步整理机器可读字段字典 |
| 2：两项真实联调 | 逐个替换 pilot 适配器 | 原 11 项回归保留；加入新接口的真实联调案例 |
| 3：扩展 | 扩至 12 项，逐事项声明覆盖 | 不把“已入库”当成“条件全部可判定” |
| 4：系统实验 | 共用数据、检索器与生成方式；比较 A/B/C | 逐题、逐轮预测与金标、引用、指标、错误分析 |
| 5：演示与 Agent | 共用入口接前端和会话服务；评估动态工具选择 | 可重复运行的多轮演示，工具轨迹、次数与超时控制 |

现有 `Workflow` 是固定编排；完成真实联调后，再在同一组工具上增加 ReAct 动态选择。保留固定工作流作对照。首轮不要求每个师弟各自开发 Agent。

### 实验约定

- 俊杰四组合：固定长度/结构切分 × 关键词/向量。金标使用与切分无关的原文定位；分别统计事项命中、正确证据 Hit@1/Hit@3，多个必要片段时补充证据覆盖率。
- 王毅两方法：同题、同检索配置比较原话与改写；检查新增事实、丢失否定、改错事项。
- 范彬两方案：同样的已知事实输入，比较直接列材料与条件判定；分别统计漏项、多项、未知处理与出处正确性。
- 系统 A：原话检索；B：改写检索；C：B 加规则与多轮澄清。固定资料与生成方式。A/B 单轮结果和 C 追加信息后的结果分开报告，并记录交互轮数。
- C 同时增加规则和澄清，只能说明组合收益。需要分辨两者贡献时，加一个“已给足事实＋规则、关闭追问”的对照。
- 调试问法与正式评测分开；同一原始场景的近似改写不要分散到调试与正式评测两侧。用新的事实组合和独立问法检查泛化。

## 9. 新旧接口过渡

现有运行入口：

```python
interpret_turn(text, active_case) -> Interpretation
evaluate_case(case) -> Assessment
retrieve_evidence(matter, version, query, references) -> tuple[Evidence, ...]
```

v1 是更完整的交换约定。接入时由楷川写适配器，先复用现有 dataclass；需要保留多缺项、结构化材料和错误状态时再扩展内部类型，避免一开始要求所有人导入整个工作流。未来 ReAct 也复用这组交换约定。

接口错误统一返回 `{"status":"error","error":{"code":"...","message":"...","retryable":false}}`；业务无结果不当异常。程序 bug 不静默转换成“用户不符合条件”。配置/依赖、离线能力、首次建库耗时与一次查询延迟需在各自 README 中说明。模型密钥通过环境配置，不写入源码。

当前还未建立机器可读 Schema、真实模块适配器、正式评测集或多轮 HTTP 接口；这些按上述阶段逐步实现。
