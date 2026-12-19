"""双样本守卫的纯逻辑测试：不调用真实模型。

守卫规则见 AGENTS.md：任何 Prompt/semantic 改动都要同时跑校准样本与冒烟样本，
两者都过（卡数≥1、逐字命中、无推测卡）才允许提交。
"""

from __future__ import annotations

from app.guard import evaluate_cards, guard_passed

SOURCE = (
    "访谈对象：HR 负责人。\n每月手工整理考勤约 40 小时。\n我们准备上考勤自动化，但还没有预算。"
    "\n推测他们明年会采购考勤系统。"
)


def test_all_cards_verbatim_pass():
    data = {
        "cards": [
            {"conclusion": "考勤整理耗时", "quote": "每月手工整理考勤约 40 小时"},
            {"conclusion": "预算未定", "quote": "还没有预算"},
        ]
    }
    result = evaluate_cards(data, SOURCE)
    assert result["kept"] == 2
    assert result["dropped_not_found"] == []
    assert result["speculative"] == []
    assert result["quote_hit_rate"] == 1.0
    assert guard_passed(result) is True


def test_fabricated_quote_fails_guard():
    data = {"cards": [{"conclusion": "编造", "quote": "每月节省 80 小时"}]}
    result = evaluate_cards(data, SOURCE)
    assert result["kept"] == 0
    assert result["dropped_not_found"]
    assert guard_passed(result) is False


def test_speculative_card_fails_guard():
    data = {
        "cards": [
            {"conclusion": "正常卡", "quote": "每月手工整理考勤约 40 小时"},
            {"conclusion": "推测卡", "quote": "推测他们明年会采购考勤系统"},
        ]
    }
    result = evaluate_cards(data, SOURCE)
    assert result["kept"] == 1
    assert result["speculative"]
    assert guard_passed(result) is False


def test_no_cards_fails_guard():
    result = evaluate_cards({"cards": []}, SOURCE)
    assert result["kept"] == 0
    assert guard_passed(result) is False
