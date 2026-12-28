# 佛山办事数据与测试集

首次使用请从下表选择自己的模块，阅读 [人工标注说明](eval-v1/README.md)，用 Excel 打开对应的 review.csv。每组的 inputs.jsonl 用于运行程序，review.csv 只用于人工审核。四组共 120 个样本、144 行标注，均为待复核场景。

| 分工 | 输入 | 复核表 | 要检查的问题 |
| --- | --- | --- | --- |
| 王毅 · 问题理解 | [36 条](eval-v1/interpretation/inputs.jsonl) | [意图和事实](eval-v1/interpretation/review.csv) | 区分首次与补发，处理短答、更正、撤回及不确定 |
| 刘俊杰 · 检索 | [36 条](eval-v1/retrieval/inputs.jsonl) | [目标文档和证据](eval-v1/retrieval/review.csv) | 24 条三水指南行号、12 条市本级和五区材料定位 |
| 范彬 · 知识图谱 | [36 条](eval-v1/kg/inputs.jsonl) | [资格与材料状态](eval-v1/kg/review.csv) | 每类事项各 3 个场景，比较事实成立、不成立与缺失 |
| 林楷川 · 多轮 Agent | [12 段对话](eval-v1/agent/inputs.jsonl) | [逐轮动作](eval-v1/agent/review.csv) | 36 轮，检查追问、切换、状态恢复、资料不足和越界回答 |

## 首批数据

[2026-12-28 来源索引](stage1/20261228/)来自[广东政务服务网](https://www.gdzwfw.gov.cn/portal/index?region=440600)和[佛山市问答知识库](https://www.foshan.gov.cn/hdjl/1111331/index.html)。采集覆盖市本级及五区，限首批 12 类事项，部分地区的同类指南未检索到。各文件中的 url 和核验日期可追溯。

| 文件 | 记录 | 用法 |
| --- | ---: | --- |
| [guides.jsonl](stage1/20261228/guides.jsonl) | 43 | 指南版本和官方链接，按实施编码定位 |
| [materials.jsonl](stage1/20261228/materials.jsonl) | 180 | parent_id 指向指南，position 对应 PDF 材料表序号。text 由地区、必要性和份数拼接 |
| [articles.jsonl](stage1/20261228/articles.jsonl) | 73 | 地方知识条目索引及 89 项附件元数据，附件正文未采集 |
| [faqs.jsonl](stage1/20261228/faqs.jsonl) | 662 | parent_id 指向文章，保留各区来源 |
| [faq_unique.jsonl](stage1/20261228/faq_unique.jsonl) | 500 | 问答全文相同的分组，sources 存问答编号，对应 faqs.jsonl 的 id |
| [faq_index.csv](stage1/20261228/faq_index.csv) | 662 | 按问答编号、分组和来源定位，借助 parent_id 或 kcode 关联指南 |
| [links.csv](stage1/20261228/links.csv) | 76 | 文章与事项的候选关系，一篇文章可跨主题 |
| [summary.json](stage1/20261228/summary.json) | 1 | 采集覆盖、时效与质量汇总 |

共 958 条来源记录，仅前四行参与计数。原 PDF 均已解析。7 份指南有本批在线 JSON，12 份使用同版本三水旧快照补充，24 份只取得 PDF，部分详情请求返回空响应。下载日期与政策生效时间分开。请核实 usage、quality_flags 和原文，特别是 hold 的 3 条、依赖业务发生日期的 214 条，以及流程中的无关模板。自动关联的 same_region 也需要业务复核。

遵循[仓库贡献指南](../../CONTRIBUTING.md)，本批正文的再分发许可尚未确认。公开分支仅提交来源索引、结构化事实、统计和项目编写的测试情景。原始 PDF、ZIP、爬虫缓存和 SQLite 留在本地。完整问答表位于采集机 var/foshan/export/faq_review.csv，完整 JSONL 位于同一目录，可按 id 关联本批索引并用 content_sha256 核对版本。第三方资料沿用来源站点的使用条件，项目代码许可不涵盖这些资料。JSON 字段说明见[字段对照表](../../docs/foshan-source-map.json)。原始三水联调数据仍在 [foshan-week1](../foshan-week1/)，既有实验的路径和版本保持不变。

## 后续批次

从仓库根目录按[采集说明](../../docs/foshan-collection.md)更新本机 var/foshan/crawl.sqlite3。同目录续跑，保留数据库。首次在其他机器运行需重新获取网络响应。扩大采集范围前按目录码和主题扩展采集配置，单独调高上限不会增加主题。

```bash
# 将当前导出整理为公开索引，拒绝覆盖已有版本。请替换日期
python3 scripts/foshan_snapshot.py data/foshan/stage2/YYYYMMDD
```

发布前核对个人信息、来源、数据使用范围、变更计数和缺失项。新批次独立保存，使用新快照评测时另建 eval-v2，保留本批输入和人工复核记录。仓库中的 SHA256SUMS 用于核验索引文件，按 LF 换行计算。
