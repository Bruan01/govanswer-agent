# 佛山两站分批采集

从仓库根目录执行，需要 Python 3.9 及以上、curl 和 Poppler 的 pdftotext。采集器使用仓库内的 [12 类事项种子](../data/foshan-week1/README.md) 与[字段对照表](foshan-source-map.json)。生成文件位于本机 var/foshan，与对话数据库、原始种子和线上问答索引分开。

## 运行

```sh
# 默认累计上限 1000，复用 24 小时内已成功校验的响应
PYTHONPATH=src python3 -m govanswer.collection --limit 1000

# 中断后重跑同一命令。需要下一阶段时在原目录调高累计上限
PYTHONPATH=src python3 -m govanswer.collection --limit 2000

# 主动在线刷新，尝试补充省站结构化详情
PYTHONPATH=src python3 -m govanswer.collection --limit 2000 --hours 0 --details

# 只使用本地缓存重新导出，不改变来源核验时间
PYTHONPATH=src python3 -m govanswer.collection --offline --limit 2000
```

保留 `var/foshan/crawl.sqlite3`。同一个目录同一时间只跑一个进程。上限按当前库中的指南、材料行、知识正文和独立 FAQ 计数。先保留原有来源，再按整组接收新来源，若下一组超限则留给下批。目录缓存、文件、附件索引及关联关系不计入上限。查看 `summary.json` 的 `deferred` 判断还有多少组待续。调高上限只接收新发现或上次超限的条目。本次主题已收完，扩题需在 sources.py 补充搜索词、目录码与题名匹配规则及对应种子，复用同一个数据库。

## 数据来源和去重

1. [广东政务服务网](https://www.gdzwfw.gov.cn/portal/index?region=440600) 按市本级和五区分开检索，核对分页总数、目录编码与实施编码。个人就业登记排除单位业务项。每份指南都核对官方 PDF 中的编码与版本。PDF 只提供下载时间的，保留空发布日期。仅版本相同才关联补充 JSON，标注为在线获取的 live、三水历史快照 pilot 或无补充的 pdf_only。省站 JSON 连接返回空响应时，当轮停用该补充请求。原 PDF 和详情接口可以不同步。
2. [佛山市问答知识库](https://www.foshan.gov.cn/hdjl/1111331/index.html) 按关键词分页，依据题名筛选 12 类业务，按 kcode 分别获取全文、公开 FAQ 与附件目录。问答编号保留在 id 中。文章标注源站列表时间、详情创建时间及更新时间。查不到制度生效日时保留未知。
3. 每个成功请求立即写入 SQLite 缓存并记录原始摘要。刷新间隔到期后会重查，网络请求数和新增条数分别统计。指南按官方实施编码、材料按实施编码和规范化名称、文章按 kcode、FAQ 按 kcode 与子项 ID 去重。内容变更写入 history，current 仅保留一份当前记录。官网重新生成的 PDF 页脚下载日期不触发业务版本更新。runs 保留每次成功入库计数。
4. 主键消失、材料更名、源站换号时默认停止替换当前库。核实后用相同目录、足够的上限和 `--archive-missing` 将已消失记录移出 current，历史仍保留。旧 PDF 以历史快照使用，读取当前清单以 guides.jsonl 为准。不能仅靠标题合并不同区的同名事项。

## 导出与审核

| export 下的文件 | 用法 |
|---|---|
| guides.jsonl 和 gd_*.pdf | 版本、来源、PDF 提取全文和可用的补充字段。模板异常以 template_review 标记 |
| materials.jsonl | 按 parent_id 回到指南，按 position 定位官方材料表，保留必要性、份数和原文 |
| articles.jsonl | 每个 kcode 一篇正文，包含附件元数据及公开链接，图片和附件正文未展开 |
| faqs.jsonl、faq_review.csv | 每个公开问答子项一行，含父知识来源。CSV 适合逐条复核 |
| faq_unique.jsonl | 按清洗后的问题和答案全文同时相等合并，保留所有来源。未做语义去重 |
| links.csv | 一篇文章可对应多个主题。文章级关联不代表所有子问题都适用 |
| summary.json | 本轮计数、质量标记、候选与待续条目。按主题统计会重复计算跨主题记录 |

关联按主题及地区分为 same_region（同区候选）、review（同区但需拆分情形或核实区划）、city_reference（仅市级参考）、topic_only（只有主题对应）。前两类也需检查正文及业务日期。涉及政务待遇的结论需对照政策原文，不能直接从链接推导。

usage 中的 hold 暂停使用，event_specific 须核实业务发生日期，reference 可作候选证据。三水出生证明通知 TSS00005584 正文列明 2025 年 5 月 20 日发布、有效期一年，尽管详情更新时间更晚，仍连同两条子问答标为 hold。规则只覆盖本批已知日期写法。作为模型语料前还应复核质量标记、地区、附件和使用范围，按来源分离训练和评测数据。网页的 `search_foshan` 工具会从本机导出读取 `reference` 记录，切分较长文本并按事项和区划筛选。见 [接入佛山采集资料](usage.md#接入佛山采集资料)。
