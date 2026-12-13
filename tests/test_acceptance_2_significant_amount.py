"""验收 2：金额 100000→120000 标记 significant=true，100000→119999 不标记。

判定是整数运算：|新−旧| × 5 ≥ 旧。用工单给的两个数直接锁定边界
（20% 恰好成立、差 1 分即不成立）。
"""

from __future__ import annotations

import pytest

from app.fields import is_significant_amount_change
from tests.conftest import freeze, t


def _amount_change(items: list[dict]) -> dict:
    for item in items:
        for change in item["changes"]:
            if change["field"] == "expected_first_year_amount_fen":
                return change
    raise AssertionError("历史里没有金额字段的变化")


def test_acceptance_2_100000_to_120000_is_significant(api):
    freeze(t(0))
    oid = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    api.set_amount(oid, 120000, at=t(1), reason="客户把首年预算提到 12 万")

    change = _amount_change(api.items(oid))
    assert change["old"] == 100000
    assert change["new"] == 120000
    assert change["significant"] is True


def test_acceptance_2_100000_to_119999_is_not_significant(api):
    freeze(t(0))
    oid = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    api.set_amount(oid, 119999, at=t(1), reason="客户压价 1 分钱")

    change = _amount_change(api.items(oid))
    assert change["old"] == 100000
    assert change["new"] == 119999
    assert change["significant"] is False


def test_acceptance_2_decrease_by_exactly_20_percent_is_significant(api):
    """递减同口径：100000 → 80000 恰好 20%，标记；80001 不标记。"""
    freeze(t(0))
    first = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    api.set_amount(first, 80000, at=t(1))
    assert _amount_change(api.items(first))["significant"] is True

    second = api.create(stage="discovery", expected_first_year_amount_fen=100000)["id"]
    api.set_amount(second, 80001, at=t(1))
    assert _amount_change(api.items(second))["significant"] is False


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (100000, 120000, True),   # 恰好 20%
        (100000, 119999, False),  # 差 1 分
        (100000, 80000, True),    # 恰好 -20%
        (100000, 80001, False),
        (100000, 100001, False),  # 0.001% 的抖动不告警
        (100000, 300000, True),
        (0, 1, True),             # 旧值为 0：字面规则恒真（无基线，仍需复核）
        (0, 0, False),
        (None, 500, False),       # 首次录入金额不算「变化」
        (500, None, False),       # 清空不适用此规则
        (100000, 100000, False),
        (1, 0, True),
    ],
)
def test_acceptance_2_significance_rule_table(old, new, expected):
    assert is_significant_amount_change(old, new) is expected


def test_acceptance_2_non_money_fields_are_never_significant(api):
    """工单只说「金额字段」附加 significant；概率等字段即便翻倍也不标记。"""
    freeze(t(0))
    oid = api.create(stage="discovery", win_probability=10)["id"]
    api.patch(oid, at=t(1), win_probability=90)

    changes = api.items(oid)[0]["changes"]
    probability = next(c for c in changes if c["field"] == "win_probability")
    assert probability["old"] == 10
    assert probability["new"] == 90
    assert probability["significant"] is False
    assert [c["field"] for c in changes] == ["win_probability"]
