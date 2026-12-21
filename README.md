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

## 接入大模型

设置模型服务地址和密钥，模型名称由服务商提供。使用本地模型时，按服务要求设置地址和密钥。

```bash
export GOVANSWER_BASE_URL="https://api.openai.com/v1"
export GOVANSWER_API_KEY="你的密钥"
govanswer --model "你的模型名称" ask "居住登记需要什么材料？" --region 示例市
```

启用模型后，问题和检索到的资料会发送至所配置的服务。生成失败或回答缺少有效来源编号时，返回检索原文，`mode` 为 `extractive_fallback`。来源编号检查不保证每句话均被证据支持。

## HTTP 接口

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

当前检索依赖词面匹配，可能漏掉同义表达或召回无关资料。服务默认监听本机，未实现鉴权、限流和审计。面向公众部署前应补充这些能力，并对政策时效、地区冲突和回答依据进行人工评估。

## 目录

```text
src/govanswer/
  agent.py          问答与模型接入
  knowledge.py      知识库加载与检索
  cli.py            命令行与 HTTP 服务
  data/demo.jsonl   虚构演示资料
```

## 参与贡献

欢迎提交 Issue 或 Pull Request，改进检索、资料更新机制和回答评估。提交资料前请确认其授权和来源，避免上传个人信息或密钥。

## 许可证

本项目采用 [MIT License](LICENSE)。
