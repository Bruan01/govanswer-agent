"""SiliconFlow transport and evidence-constrained answer rendering."""

import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


DEFAULT_CONFIG = {
    "provider": "siliconflow", "base_url": "https://api.siliconflow.cn/v1",
    "model": "", "enabled": False, "temperature": 0.2, "max_tokens": 1024,
    "timeout": 30, "api_key": "",
    "max_steps": 8,
}
BASE_URLS = ("https://api.siliconflow.cn/v1", "https://api.siliconflow.com/v1")


class ProviderError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_config(data, previous):
    if not isinstance(data, dict):
        raise ValueError("配置应为 JSON 对象。")
    config = {**DEFAULT_CONFIG, **previous}
    for key in ("base_url", "model", "enabled", "temperature", "max_tokens", "timeout", "max_steps"):
        if key in data:
            config[key] = data[key]
    if not isinstance(config["base_url"], str) or config["base_url"].rstrip("/") not in BASE_URLS:
        raise ValueError("请选择硅基流动官方 API 地址。")
    config["base_url"] = config["base_url"].rstrip("/")
    if not isinstance(config["model"], str) or len(config["model"]) > 200:
        raise ValueError("模型 ID 格式不正确。")
    config["model"] = config["model"].strip()
    if type(config["enabled"]) is not bool:
        raise ValueError("启用状态应为布尔值。")
    for key, lower, upper in (("temperature", 0, 2), ("max_tokens", 64, 8192), ("timeout", 5, 60), ("max_steps", 2, 12)):
        value = config[key]
        if type(value) not in (int, float) or not lower <= value <= upper:
            raise ValueError(f"{key} 应在 {lower} 至 {upper} 之间。")
        if key != "temperature" and type(value) is not int:
            raise ValueError(f"{key} 应为整数。")
    if data.get("clear_key") is True:
        config["api_key"] = ""
    elif data.get("api_key"):
        key = data["api_key"]
        if not isinstance(key, str) or not 8 <= len(key) <= 512 or any(c.isspace() for c in key):
            raise ValueError("API Key 格式不正确。")
        config["api_key"] = key
    if config["enabled"] and (not config["api_key"] or not config["model"]):
        raise ValueError("请先填写 API Key 和模型 ID，再启用模型回答。")
    return config


def public_config(config):
    result = {key: value for key, value in config.items() if key != "api_key"}
    result["key_configured"] = bool(config.get("api_key"))
    return result


class SiliconFlow:
    def request(self, config, path, payload=None):
        if not config.get("api_key"):
            raise ProviderError("尚未填写 API Key。")
        if config["base_url"] not in BASE_URLS:
            raise ProviderError("API 地址不在已配置的官方地址范围内。")
        headers = {"Authorization": "Bearer " + config["api_key"], "Content-Type": "application/json"}
        request = Request(config["base_url"] + path, headers=headers,
                          data=json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None)
        try:
            with build_opener(NoRedirect()).open(request, timeout=config["timeout"]) as response:
                raw = response.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise ProviderError("API 响应超过大小上限。")
            return json.loads(raw)
        except HTTPError as exc:
            explanations = {401: "API Key 校验失败。", 403: "账号或模型权限不足。",
                            404: "模型或接口不存在。", 429: "请求触发限流，请稍后再试。"}
            raise ProviderError(explanations.get(exc.code, f"API 请求失败（HTTP {exc.code}）。")) from None
        except (URLError, TimeoutError, OSError):
            raise ProviderError("API 连接未完成，请检查网络或稍后重试。") from None
        except (ValueError, TypeError):
            raise ProviderError("API 返回的内容格式不正确。") from None

    def models(self, config):
        result = self.request(config, "/models?sub_type=chat")
        try:
            return sorted({row["id"] for row in result["data"] if isinstance(row.get("id"), str)})
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("模型列表格式不正确。") from None

    def completion(self, config, messages, max_tokens=None):
        if not config.get("model"):
            raise ProviderError("请先填写或选择模型 ID。")
        result = self.request(config, "/chat/completions", {
            "model": config["model"], "messages": messages, "stream": False,
            "temperature": config["temperature"], "max_tokens": max_tokens or config["max_tokens"],
        })
        try:
            answer = result["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("empty response")
            usage = result.get("usage", {})
            usage = {key: value for key, value in usage.items()
                     if key in ("prompt_tokens", "completion_tokens", "total_tokens") and type(value) is int}
            # Only the final answer and usage are retained; reasoning_content is never exposed.
            return answer.strip(), usage
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            raise ProviderError("模型未返回有效回答正文。") from None

    def step(self, config, messages, tools):
        result = self.request(config, "/chat/completions", {
            "model": config["model"], "messages": messages, "tools": tools,
            "tool_choice": "auto", "stream": False, "temperature": config["temperature"],
            "max_tokens": config["max_tokens"],
        })
        try:
            message = result["choices"][0]["message"]
            if not isinstance(message, dict):
                raise ValueError("invalid message")
            # Never copy reasoning_content or other private model fields into traces.
            content = message.get("content")
            calls = message.get("tool_calls", [])
            if content is not None and not isinstance(content, str):
                raise ValueError("invalid content")
            if not isinstance(calls, list) or len(calls) > 8:
                raise ValueError("invalid tool calls")
            usage = result.get("usage") or {}
            usage = {key: value for key, value in usage.items()
                     if key in ("prompt_tokens", "completion_tokens", "total_tokens")
                     and type(value) is int and value >= 0}
            return {"role": "assistant", "content": content, "tool_calls": calls}, usage
        except (KeyError, IndexError, ValueError, TypeError, AttributeError):
            raise ProviderError("模型未返回有效工具调用或回答正文。") from None

    def test(self, config):
        started = time.monotonic()
        text, usage = self.completion(config, [{"role": "user", "content": "请只回复：连接成功"}], max_tokens=64)
        return {"ok": True, "model": config["model"], "latency_ms": round((time.monotonic() - started) * 1000),
                "reply": text[:500], "usage": usage}
