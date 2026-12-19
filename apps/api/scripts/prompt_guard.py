"""Prompt 双样本守卫：改 Prompt / semantic_version 前必须跑通。

用法（需已配置模型，会消耗少量额度）：
    .venv\\Scripts\\python.exe scripts\\prompt_guard.py

判定：两个样本各自满足 —— 至少 1 张卡、引用逐字命中、无推测卡。
任一样本失败即退出码 1，禁止提交。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.guard import evaluate_cards, guard_passed  # noqa: E402
from app.llm import LLMClient  # noqa: E402
from app.units import A1_SYSTEM  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
SAMPLES = ("calibration_chenhai_20261219.txt", "desensitized_interview.txt")


def run_one(name: str) -> dict:
    path = FIXTURES / name
    text = path.read_text(encoding="utf-8")
    client = LLMClient()
    data, meta = client.complete_json(A1_SYSTEM, text, effort="medium", max_completion_tokens=8000)
    result = evaluate_cards(data, text)
    result["finish_reason"] = meta.get("finish_reason")
    result["duration_ms"] = meta.get("duration_ms")
    result["passed"] = guard_passed(result)
    return result


def main() -> int:
    report = {}
    ok = True
    for name in SAMPLES:
        result = run_one(name)
        report[name] = result
        ok = ok and result["passed"]
        print(f"[{'PASS' if result['passed'] else 'FAIL'}] {name}: {json.dumps(result, ensure_ascii=False)}")
    print(json.dumps({"guard": "passed" if ok else "failed"}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
