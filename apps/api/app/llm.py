"""模型适配层：OpenAI 兼容 Chat Completions。

未配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 时一律抛 NeedsConfiguration，
绝不用规则拼接或示例文本冒充模型输出。
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from .config import get_settings


class NeedsConfiguration(RuntimeError):
    """模型未配置。调用方必须把 run 置为 needs_configuration 并停止。"""


class LLMError(RuntimeError):
    """模型调用失败（网络、鉴权、返回不可解析）。"""


def is_configured() -> bool:
    return get_settings().llm_configured


def _extract_json(text: str) -> Any:
    """容忍 ```json 包裹与前后解释文字。"""
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start = min(
        [i for i in (candidate.find("{"), candidate.find("[")) if i >= 0],
        default=-1,
    )
    if start < 0:
        raise LLMError("模型返回中未找到 JSON")
    end_obj = candidate.rfind("}")
    end_arr = candidate.rfind("]")
    end = max(end_obj, end_arr)
    if end <= start:
        raise LLMError("模型返回 JSON 不完整")
    try:
        return json.loads(candidate[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError("模型返回 JSON 无法解析") from exc


class LLMClient:
    def __init__(self) -> None:
        self.settings = get_settings()

    def complete_json(self, system: str, user: str) -> tuple[Any, dict]:
        if not self.settings.llm_configured:
            raise NeedsConfiguration("LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 未配置")
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        }
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = httpx.post(
                url, json=payload, headers=headers, timeout=self.settings.llm_timeout_seconds
            )
        except httpx.HTTPError as exc:
            raise LLMError("模型请求失败（网络）") from exc
        if resp.status_code >= 400:
            raise LLMError(f"模型返回 HTTP {resp.status_code}")
        try:
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as exc:
            raise LLMError("模型响应结构不符合 OpenAI 兼容格式") from exc
        usage = body.get("usage") or {}
        cost = None  # 未知即 null，不编造
        return _extract_json(content), {
            "model": self.settings.llm_model,
            "usage": usage,
            "cost": cost,
        }
