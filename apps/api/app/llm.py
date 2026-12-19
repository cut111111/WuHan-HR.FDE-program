"""模型适配层：OpenAI 兼容 Chat Completions（当前对接 MiniMax）。

约束（与用户约定一致）：
- 只把 `choices[0].message.content` 当作业务结果；`reasoning_content`（思考过程）
  一律忽略，既不入工件、不入导出，也不写业务日志（只记一个布尔值）。
- 每次请求**显式**发送 `reasoning_effort`，不依赖供应商默认值；按单元配置。
- 输出上限使用 `max_completion_tokens`，按单元配置。
- 不发送 `temperature` / `top_p`（供应商侧固定），可重复性靠 schema 校验与原文核对。
- 不假设 `response_format` / JSON mode 可用：用提示词约束 JSON，再解析 + 结构校验；
  解析失败最多重试 `llm_parse_retries` 次并记录。
- `finish_reason == "length"` 视为输出截断：自动放大上限重试一次，仍截断则抛
  `output_truncated`，绝不把空 content 或半截 JSON 当结果。
- 未配置 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 时抛 NeedsConfiguration。
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from .config import get_settings


class NeedsConfiguration(RuntimeError):
    """模型未配置。调用方必须把 run 置为 needs_configuration 并停止。"""


class LLMError(RuntimeError):
    """模型调用失败。code 用于落库与汇报，message 不含密钥与原文。"""

    def __init__(self, message: str, code: str = "llm_error") -> None:
        super().__init__(message)
        self.code = code


def _extract_json(text: str) -> Any:
    """容忍 ```json 包裹与前后解释文字；不完整 JSON 直接失败，不当结果。"""
    fenced = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    candidate = fenced.group(1) if fenced else text
    start = min(
        [i for i in (candidate.find("{"), candidate.find("[")) if i >= 0],
        default=-1,
    )
    if start < 0:
        raise LLMError("模型返回中未找到 JSON", code="json_not_found")
    end_obj = candidate.rfind("}")
    end_arr = candidate.rfind("]")
    end = max(end_obj, end_arr)
    if end <= start:
        raise LLMError("模型返回 JSON 不完整", code="json_incomplete")
    try:
        return json.loads(candidate[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError("模型返回 JSON 无法解析", code="json_invalid") from exc


def _pick(d: dict, *keys: str) -> int | None:
    for k in keys:
        v = d.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            return v
    return None


def extract_usage(body_usage: dict | None) -> dict:
    """归一化 usage：输入 / 缓存读取 / 输出 / 总计。缺失即 None，不补零、不估算。"""
    usage = body_usage if isinstance(body_usage, dict) else {}
    details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
    cached = None
    if isinstance(details, dict):
        cached = _pick(details, "cached_tokens", "cache_read_tokens")
    if cached is None:
        cached = _pick(
            usage,
            "cached_tokens",
            "cache_read_input_tokens",
            "prompt_cache_hit_tokens",
            "input_cache_read",
        )
    input_tokens = _pick(usage, "prompt_tokens", "input_tokens")
    output_tokens = _pick(usage, "completion_tokens", "output_tokens")
    total = _pick(usage, "total_tokens")
    return {
        "input_tokens": input_tokens,
        "cached_input_tokens": cached,
        "output_tokens": output_tokens,
        "total_tokens": total,
    }


def estimate_cost(usage: dict) -> dict | None:
    """按公开单价估算成本（CNY）；usage 缺失时返回 None，编造不替代未知。"""
    s = get_settings()
    inp = usage.get("input_tokens")
    out = usage.get("output_tokens")
    if inp is None or out is None:
        return None
    cached = usage.get("cached_input_tokens") or 0
    uncached = max(0, inp - cached)
    amount = (
        uncached * s.llm_price_input_per_mtok
        + cached * s.llm_price_cached_per_mtok
        + out * s.llm_price_output_per_mtok
    ) / 1_000_000
    return {
        "currency": "CNY",
        "amount": round(amount, 8),
        "estimated": True,
        "note": "估算，以账单为准",
        "price_ref": s.llm_price_label,
        "prices_per_mtok": {
            "input": s.llm_price_input_per_mtok,
            "cached_input": s.llm_price_cached_per_mtok,
            "output": s.llm_price_output_per_mtok,
        },
        "cache_assumption": "接口未返回缓存命中数时按 0 计",
    }


class LLMClient:
    """一次实例可复用；每次调用显式传 effort 与输出上限。"""

    def __init__(self, model: str | None = None) -> None:
        self.settings = get_settings()
        # 仅用于 A/B 影子对比：显式指定模型名，不改变默认配置
        self.model = (model or "").strip() or None

    def _payload(self, system: str, user: str, effort: str, max_completion_tokens: int) -> dict:
        return {
            "model": self.model or self.settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            # 显式发送，绝不依赖供应商默认（默认 max）
            "reasoning_effort": effort,
            "max_completion_tokens": int(max_completion_tokens),
            "stream": False,
        }

    def _post(self, payload: dict) -> httpx.Response:
        settings = self.settings
        url = settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        attempts = max(0, settings.llm_max_retries) + 1
        last_error = ""
        resp: httpx.Response | None = None
        for i in range(attempts):
            try:
                resp = httpx.post(url, json=payload, headers=headers, timeout=settings.llm_timeout_seconds)
            except httpx.TimeoutException as exc:
                last_error = "timeout"
                if i + 1 < attempts:
                    time.sleep(min(2**i, 4))
                    continue
                raise LLMError(f"模型请求超时（已重试 {attempts - 1} 次）", code="timeout") from exc
            except httpx.HTTPError as exc:
                last_error = "network"
                if i + 1 < attempts:
                    time.sleep(min(2**i, 4))
                    continue
                raise LLMError("模型请求失败（网络）", code="network") from exc

            if resp.status_code in (429, 500, 502, 503, 504) and i + 1 < attempts:
                last_error = f"http_{resp.status_code}"
                time.sleep(min(2**i, 4))
                continue
            break

        assert resp is not None
        if resp.status_code >= 400:
            # 不把响应体写进错误信息，避免回显敏感内容
            raise LLMError(f"模型返回 HTTP {resp.status_code}（{last_error or 'error'}）", code="http_error")
        return resp

    def complete_json(
        self,
        system: str,
        user: str,
        *,
        effort: str,
        max_completion_tokens: int,
    ) -> tuple[Any, dict]:
        """返回 (解析后的 JSON, meta)。meta 只含可汇报的指标，不含 prompt 原文。"""
        if not self.settings.llm_configured:
            raise NeedsConfiguration("LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 未配置")

        settings = self.settings
        effort = (effort or "medium").strip()
        budget = int(max_completion_tokens)
        started = time.monotonic()
        parse_retries = 0
        bumped = False
        total_requests = 0
        last_code = ""
        last_message = ""

        while True:
            payload = self._payload(system, user, effort, budget)
            total_requests += 1
            resp = self._post(payload)

            try:
                body = resp.json()
                message = body["choices"][0]["message"]
                content = message.get("content")
                finish_reason = str(body["choices"][0].get("finish_reason") or "")
            except (KeyError, IndexError, ValueError, AttributeError) as exc:
                raise LLMError("模型响应结构不符合 OpenAI 兼容格式", code="bad_response") from exc

            usage = extract_usage(body.get("usage"))
            duration_ms = int((time.monotonic() - started) * 1000)
            meta_base = {
                "model": body.get("model") or settings.llm_model,
                "reasoning_effort": effort,
                "finish_reason": finish_reason,
                "usage": usage,
                "duration_ms": duration_ms,
                "requests": total_requests,
                "parse_retries": parse_retries,
                "max_completion_tokens": budget,
                "reasoning_present": bool(message.get("reasoning_content")),
                "cost": estimate_cost(usage),
            }

            # 截断：放大一次上限再试；仍截断就明确失败，不落半截结果
            if finish_reason == "length":
                cap = settings.llm_truncation_bump_cap
                if not bumped and budget < cap:
                    bumped = True
                    budget = min(budget * 2, cap)
                    continue
                raise LLMError(
                    f"output_truncated：输出超过 max_completion_tokens={budget}，未入库",
                    code="output_truncated",
                )

            if not isinstance(content, str) or not content.strip():
                raise LLMError("模型返回 content 为空（reasoning_content 不作为业务结果）", code="empty_content")

            try:
                data = _extract_json(content)
            except LLMError as exc:
                last_code, last_message = exc.code, str(exc)
                if parse_retries < max(0, settings.llm_parse_retries):
                    parse_retries += 1
                    continue
                raise LLMError(
                    f"JSON 解析失败（已重试 {parse_retries} 次）：{last_message}",
                    code="json_unparsable",
                ) from exc

            meta_base["parse_retries"] = parse_retries
            meta_base["duration_ms"] = int((time.monotonic() - started) * 1000)
            meta_base["truncation_bump"] = bumped
            return data, meta_base
