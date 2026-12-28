# 贡献指南

欢迎通过 Issue 描述问题或建议，通过 Pull Request 提交修改。

- 修改前阅读 README，保持命令行和 HTTP 接口的使用说明同步。
- 知识库示例使用虚构内容；真实资料应注明来源并确认再分发许可。
- 提交时说明修改内容、使用方式和已进行的验证。

## 从任务到合并

一个任务开一个短期分支。开始前同步主分支，例如：

```bash
git switch main
git pull --ff-only origin main
git switch -c feat/retrieval
```

## 模块边界

| 负责人 | 主要修改目录 | 对外入口 |
| --- | --- | --- |
| 王毅 | `src/govanswer/interpretation/` | `interpret_turn_v1` |
| 刘俊杰 | `src/govanswer/retrieval/` | `retrieve_evidence`、`fetch_evidence` |
| 范彬 | `src/govanswer/kg/` | `evaluate_case` |
| 林楷川 | `src/govanswer/app/` | `create_pilot_workflow`、`create_server` |

模块间按 [v1 接口](docs/integration-contract-v1.md)交换数据。跨模块修改请在 PR 说明涉及的目录、接口和回归场景。共享类型在 `src/govanswer/contracts.py`，模块评测数据在 `data/foshan/eval-v1/`，测试按功能放在 `tests/`。

## 提交与终审

1. 运行 `PYTHONPATH=src python3 -m unittest discover -s tests -v`，按文件提交修改，执行 `git push -u origin HEAD`。
2. 向 `main` 发起 PR，按模板填写复现步骤。开发中可用 Draft，准备好终审再点 Ready for review。
3. GitHub Actions 运行代码检查、测试和密钥扫描。把 PR 链接交给 Codex，在单独的工作树和会话里审查。报告应注明 PR 最新提交、文件和行号、风险和复现条件。
4. 作者在原分支处理反馈并推送。如有冲突，同步 main，解决冲突后重跑测试。终审前核对 Codex 报告与 PR 的最新提交是否一致。
5. 请 @Bruan01 结合审查报告和检查结果终审。有问题选 Request changes，通过选 Approve。必需检查通过、讨论解决且无合并冲突时，GitHub 自动 Squash 合并并清理同仓库的功能分支。

检查失败可在 Actions 查看日志。若组员的 PR 没有自动排队，请检查 GovAnswer auto-merge。主分支的审批规则由仓库 Rulesets 管理。

管理员自己发起的 PR 仍需完成两项必需检查。请管理员在 PR 页面终审后手动合并。
