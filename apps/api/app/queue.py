"""Redis 任务队列：API 入队，Worker 出队。"""

from __future__ import annotations

import json

import redis

from .config import get_settings


def _client() -> redis.Redis:
    s = get_settings()
    return redis.Redis(
        host=s.redis_host,
        port=s.redis_port,
        password=s.redis_password or None,
        socket_connect_timeout=3,
        socket_timeout=5,
        decode_responses=True,
    )


def queue_name() -> str:
    return get_settings().run_queue_name


def enqueue_run(run_id: str, trace_id: str) -> bool:
    """入队；Redis 不可用时返回 False，由调用方把 run 标成 failed（不静默丢任务）。"""
    try:
        client = _client()
        client.rpush(queue_name(), json.dumps({"run_id": run_id, "trace_id": trace_id}))
        client.close()
        return True
    except Exception:  # noqa: BLE001
        return False


def dequeue_run(timeout: int = 5) -> dict | None:
    try:
        client = _client()
        item = client.blpop(queue_name(), timeout=timeout)
        client.close()
    except Exception:  # noqa: BLE001
        return None
    if not item:
        return None
    try:
        return json.loads(item[1])
    except (ValueError, IndexError):
        return None


def queue_depth() -> int | None:
    try:
        client = _client()
        depth = int(client.llen(queue_name()))
        client.close()
        return depth
    except Exception:  # noqa: BLE001
        return None
