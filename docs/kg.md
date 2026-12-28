# 政务知识图谱设计说明（12 份指南）

## 1. 数据与产物

| 文件 | 说明 |
| --- | --- |
| `src/govanswer/data/kg/source/FS-*.json` | 12 份指南原始 JSON（从 `E:\study\政务模型\foshan-week1\source\json` 复制而来） |
| `src/govanswer/data/kg/entities.jsonl` | 实体（392 个：12 Matter、5 Department、3 Channel、58 Material、55 Condition、55 Fact、204 LegalBasis） |
| `src/govanswer/data/kg/relations.jsonl` | 关系（434 条） |
| `src/govanswer/data/kg/schema.json` | 实体/关系类型说明 |
| `src/govanswer/data/kg/summary.json` | 构建统计（按类型、按事项） |
| `src/govanswer/kg/rules.py` | 人工整理的事实、资格条件、材料触发规则 |
| `src/govanswer/kg/build.py` | 构建与原文依据校验 |
| `src/govanswer/kg/query.py` | 三值条件求值、材料推导、diff |
| `src/govanswer/kg/cli.py` | `govanswer kg ...` 命令行 |

重建命令（默认读取内置 source，写入包内 data/kg）：

```bash
govanswer kg build
```

## 2. 实体类型

| 类型 | 说明 | 主要属性 | 例子 |
| --- | --- | --- | --- |
| Matter | 政务服务事项 | guide、name、version、task_code、dept_name、handle_types、promise_days、eligibility |
| Department | 办理部门 | code、name | 佛山市三水区社会保险基金管理局 |
| Material | 申请材料 | name、need_level（必要/非必要/容缺后补）、material_type、source_type、accept_standard、remark、fill_explian、trigger_ids |
| Condition | 条件 | condition_id、kind（eligibility/notice/material_trigger）、expr、facts |
| Fact | 用户事实字段 | key、name、question、type（bool/int/enum）、choices、unit |
| Channel | 办理方式 | name（网上办理/窗口办理/快递申请） |
| LegalBasis | 法律依据条目 | number、order、effective_date、url、content_excerpt |

## 3. 关系类型

| 关系 | 方向 | 含义 |
| --- | --- | --- |
| REQUIRES_MATERIAL | Matter → Material | 事项要求的材料（`need_level` 在关系属性上） |
| REQUIRES_CONDITION | Matter → Condition | 事项的资格条件（eligibility）或提示（notice） |
| TRIGGERS_MATERIAL | Condition(material_trigger) → Material | 条件满足时追加该材料 |
| USES_FACT | Condition → Fact | 条件依赖的事实字段 |
| HANDLED_BY | Matter → Department | 办理部门 |
| AVAILABLE_VIA | Matter → Channel | 可用的办理方式 |
| HAS_LEGAL_BASIS | Matter → LegalBasis | 法律依据 |

## 4. 原文依据（溯源）

除 Fact 外，每个实体/关系都有 `evidence` 列表，元素形如：

```json
{"guide": "FS-001", "version": "50", "field": "AUDIT_MATERIAL[3].FILL_EXPLIAN",
 "quote": "若失业人员为灵活就业身份参加失业保险的申领人员，需如实、完整填写该份申请表。"}
```

- `field` 是源 JSON 中的 1-based 路径（`AUDIT_ITEM.ACCEPT_CONDITION`、`AUDIT_MATERIAL[4].ACCEPT_STAND`、`AUDIT_ITEM.LAW[2].ACCORDINGNUMBER` 等）；
- 构建时对每条 evidence 重新解析字段并断言 `quote` 是字段值的子串，不通过则构建失败；
- Fact 的 evidence 是引用它的条件/触发条件的原文依据（去重后合并）。

## 5. 条件与三值逻辑

条件表达式是事实上的布尔表达式，支持 `and / or / not / eq / ne / in / >= / > / <= / <`。事实取值可能缺失，按三值逻辑求值：

- `and`：任一 False → False；否则任一 None → None；否则 True；
- `or`：任一 True → True；否则任一 None → None；否则 False；
- 事实缺失 → None；条件状态分别为 满足 / 不满足 / 待确认。

每个事项有一个 `eligibility` 表达式，引用 `eligibility` 类型的条件（如 FS-012 是三条入户路径的 `or`，FS-001 是三条条件的 `and`）。`notice`（提示）不参与 eligibility 阻断判断。

材料状态推导：

1. 有 `material_trigger` 条件：触发值为 True → 确定需要；False → 不需要；None → 待确认；多个触发条件取 `or`。
2. 无触发条件：`必要` / `容缺后补` → 确定需要；`非必要` → 待确认（视窗口要求）。

## 6. 事实字段（示例）

`govanswer kg facts FS-001` 会列出该事项可用字段（key/type/choices/question）。例如：

| key | 类型 | 问题 |
| --- | --- | --- |
| insurance_months | int | 您失业前累计缴纳失业保险费多少个月？（满一年为12个月） |
| involuntary_job_loss | bool | 您上一次工作是因为被裁员、辞退、合同到期不续签等非本人意愿原因结束的吗？ |
| insurance_type | enum(employee/flexible) | 您以什么身份参加失业保险？ |
| application_actor | enum(self/delegate) | 这次是本人办理，还是委托他人代办？ |

## 7. 查询与 diff 示例

```bash
govanswer kg query FS-001 --facts-file examples/kg/fs001_complete.json
govanswer kg diff FS-001 --before-file examples/kg/fs001_complete.json \
  --change-file examples/kg/fs001_change_delegate.json
```

`query` 输出包含：

- `eligibility`（eligible / not_eligible / unknown）及文字；
- 每个条件的 `status`、缺失事实、原文依据；
- 每个材料的 `status`（required/confirm/not_needed）、原因、触发条件；
- `missing_facts`（key、问题、为什么需要）与 `next_questions`。

`diff` 输出 `added` / `removed` / `status_changed` / `condition_changes` / `changed_facts` / 修改后的材料清单。

## 8. 已覆盖的条件变化（示例）

- FS-001：委托他人 → 增加个人委托书、代办人身份证明/被委托人承诺书；无法提供解除证明 → 去掉解除证明、增加告知承诺书；社保卡不可用 → 增加银行存折/借记卡。
- FS-001：灵活就业身份 → 增加灵活就业人员失业保险待遇申请表；退役军人 → 增加退役军人材料。
- FS-002：机构外出生 → 增加亲子鉴定证明、亲子关系声明；非母亲申领 → 增加授权委托书；缺父/母信息 → 增加书面声明；机构内且母亲信息无法核实、父亲申领 → 增加亲子鉴定证明。
- FS-004/005：未满16周岁 → 增加监护人材料。
- FS-006：地址变更 → 增加地址变更证明材料；换领 → 交回原证（港澳居民居住证）。
- FS-008：补领结婚证 ↔ 补领离婚证 → 双人照片 / 单人照片互换。
- FS-009：2026 年前/后 → 信息采集表 / 佛山市生育保险信息采集表；委托代办、参保不满 12 个月或单位账户问题 → 增加委托书等；原单位注销 → 增加注销证明。
- FS-010：毕业2年内高校毕业生 → 增加毕业证书；就业困难人员且在外市登记 → 增加《就业创业证》。
- FS-011：需打印《就业创业证》/信息记录 → 增加照片/就业创业证。
- FS-012：稳定就业路径 → 增加连续3年参保缴费记录/营业执照。

## 9. 已知边界

- 条件来自自然语言的人工整理，个别兜底条款（FS-009“符合享受生育保险相关待遇”、FS-001“高风险情形”等）只能作为事实字段询问，无法完全自动判定；
- FS-012 的入户材料是“多项合一”的清单，这里把社保缴费记录挂到稳定就业路径，其余列为基础/容缺材料；
- 材料清单的 `need_level` 仍保留原文的 必要/非必要/容缺后补，但最终状态由触发条件决定；
- 资格不满足（`not_eligible`）时，查询仍会输出条件材料并附提示“仅供参考”，不会把材料状态强制改成“不需要”。

## 两项试点的 v1 接口

`govanswer.kg.evaluate_case(request)` 接收 `api_version="1"`、
`snapshot_id="foshan-week1-20261221"`、`region_code="440607"`、
`matter_id`、`guide_version`、`goal` 及当前 `facts`。
FS-001 用版本 50，FS-002 用版本 13。返回状态、条件、材料、本目标的缺失事实
和知识缺口。证据返回指南版本、官方链接及共用正文行号。

| 事项 | 两项试点已核对接口 | 仍须人工核实的示例 |
| --- | --- | --- |
| FS-001 | 资格、材料、办理方式、办理地点、代办、解除证明、支付资料 | 退役军人材料的具体适用条件 |
| FS-002 | 资格、材料、办理方式、办理地点、亲子鉴定 | 无法取得母亲委托书时的替代办理方式 |
| 其他十项 | 独立 `kg query` 提供结构化规则与原始字段证据 | v1 按目标查询、行号映射和独立业务案例仍待验收 |

同一会话的 FS-002 `application_actor` 在边界映射为图谱内部办理人字段。
FS-001 同时收到月数和满一年标记时，以月数重算。只有满一年标记时保留明确已知结果。
原始 FS-001 材料第 6 项拆成支付资料和高风险证明，二者保留相同来源材料编号。
网页仍通过现有 pilot 适配器运行，接入此规则接口和组员检索是后续联调。

## 10. 关系图可视化

```bash
govanswer kg viz --out viz
```

生成 12 张 `viz/matter-FS-*.svg` 和入口页 `viz/index.html`（下拉切换事项）。布局为四层：

- 第 1 列：Matter；第 2 列：Condition（资格/提示/触发）；第 3 列：Material；第 4 列：Fact；
- 边：`REQUIRES_CONDITION`（实线蓝）、`USES_FACT`（细灰）、`TRIGGERS_MATERIAL`（橙）、`REQUIRES_MATERIAL`（虚线）；
- 颜色：资格=蓝、提示=青、触发=橙；必要=绿、非必要=灰、容缺后补=紫；事实=浅灰；
- 纯 SVG，无第三方依赖；节点带 `<title>` 悬停可看完整名称。

## 11. 对比实验

```bash
govanswer kg eval --out reports
```

- 金标：`data/kg/eval_cases.json` —— 30 个完整事实案例（覆盖 12 个事项）与 14 个“只改一个事实”的对比对；
- 方法：原文直取（全部材料）、原文直取（仅“必要”材料）、图谱推理（仅 `status == required`）；
- 指标：材料集合的 micro/macro Precision/Recall/F1、完全匹配率、变化材料的增删 F1 与完全正确率；
- 产物：`reports/comparison.md`、`comparison.csv`、`comparison_pairs.csv`、`test_cases.md`、`test_cases.csv`、`test_pairs.csv`、`eval_cases.json`。

当前回归集的材料 micro F1 为 0.725（原文全部）、0.818（原文必要）和 1.000（图谱）。材料变更完全匹配为 1/14、1/14 和 14/14。

**重要限制**：金标与规则由同一作者依据同一份指南整理（同源偏差），图谱的 100% 只说明“规则与金标一致”，不代表对其他表述/事项的泛化能力；报告里已写明该局限，建议后续加第二标注者或留出盲测。
