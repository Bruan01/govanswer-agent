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

问题处理、检索、规则图谱和主流程可分别使用 `feat/query-processing`、
`feat/retrieval`、`feat/knowledge-graph` 和 `feat/workflow`。接口调整请写清输入、输出和受影响的调用方。

1. 运行 `PYTHONPATH=src python3 -m unittest discover -s tests -v`，按文件提交修改，执行 `git push -u origin HEAD`。
2. 向 `main` 发起 PR，按模板填写复现步骤。开发中可用 Draft，准备好终审再点 Ready for review。
3. 检查 GovAnswer tests、GovAnswer secret scan 和 GovAnswer AI。前两项检查通过后，AI 在 GitHub 托管运行器上读取文本差异，发布中文评论。绿灯表示初审已完成。大改动最多审查三段，每段约 9800 字符。请人工核对缺失、截断和二进制内容。
4. 作者在原分支处理反馈并推送。发生冲突时执行 `git fetch origin`、`git merge origin/main`，解决冲突、测试并推送。变更会触发复审。
5. 请 @Bruan01 对照最新提交的 AI 评论和验证结果终审。有问题选 Request changes，通过选 Approve。所有必需检查通过、讨论解决且无合并冲突时，GitHub 自动 Squash 合并并清理同仓库的功能分支。

检查失败可在 Actions 查看日志，临时下载失败可重跑。若 PR 显示未开启自动合并，请检查 GovAnswer review 中的 auto-merge 任务。主分支的审批规则由仓库 Rulesets 管理。

管理员自己发起的 PR 仍需完成三项检查。GitHub 不允许作者批准自己的 PR，因此 @Bruan01 自己发起的 PR 不会自动排队。请在 PR 页面人工核对报告，选择管理员手动合并。管理员权限按角色生效，处理其他人的 PR 时请使用正常的 Approve 流程。
