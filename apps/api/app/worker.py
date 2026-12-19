"""Worker：从 Redis 队列取任务并执行 Agent 运行。

启动：
    apps\\api\\.venv\\Scripts\\python.exe -m app.worker
单次执行（用于测试/排障）：
    ... -m app.worker --once
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import time

import redis
from sqlalchemy import select

from .config import get_settings
from .db import SessionLocal
from .models import AgentRun
from .queue import dequeue_run, queue_name
from .runner import execute_run
from .storage import get_storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("hrfde.worker")

_running = True


def _stop(signum, frame) -> None:  # noqa: ANN001, ARG001
    global _running
    _running = False


def heartbeat(status: str = "idle") -> None:
    s = get_settings()
    try:
        client = redis.Redis(
            host=s.redis_host,
            port=s.redis_port,
            password=s.redis_password or None,
            socket_connect_timeout=2,
            socket_timeout=2,
            decode_responses=True,
        )
        client.set("hrfde:worker:status", status, ex=30)
        client.close()
    except Exception:  # noqa: BLE001
        pass


def process_one() -> bool:
    item = dequeue_run(timeout=1)
    if not item:
        return False
    run_id = item.get("run_id", "")
    if not run_id:
        return True
    heartbeat("busy")
    with SessionLocal() as db:
        run = db.get(AgentRun, run_id)
        if run is None:
            logger.warning("run %s 不存在，跳过", run_id)
            return True
        logger.info("执行 run=%s unit=%s", run.id, run.unit)
        try:
            execute_run(db, run, get_storage())
        except Exception:  # noqa: BLE001
            logger.exception("run %s 执行异常", run_id)
            db.rollback()
            run = db.get(AgentRun, run_id)
            if run is not None and run.status in {"queued", "running"}:
                run.status = "failed"
                run.error = "worker_crashed"
                db.commit()
        logger.info("完成 run=%s status=%s", run_id, db.get(AgentRun, run_id).status)
    heartbeat("idle")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="HR FDE agent run worker")
    parser.add_argument("--once", action="store_true", help="只处理一个任务后退出")
    args = parser.parse_args()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    s = get_settings()
    logger.info("worker 启动，队列=%s", queue_name())

    # 启动时把残留的 running 任务标成 failed，避免永远卡住
    with SessionLocal() as db:
        stale = db.scalars(select(AgentRun).where(AgentRun.status == "running")).all()
        for run in stale:
            run.status = "failed"
            run.error = "worker_restarted"
        if stale:
            db.commit()
            logger.warning("清理 %d 个中断的 running 任务", len(stale))

    while _running:
        heartbeat("idle")
        try:
            worked = process_one()
        except Exception:  # noqa: BLE001
            logger.exception("worker 主循环异常")
            worked = False
        if args.once:
            break
        if not worked:
            time.sleep(max(1, s.worker_poll_seconds))

    logger.info("worker 退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
