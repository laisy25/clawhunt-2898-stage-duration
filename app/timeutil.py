"""时区与结算日边界。

「阶段停留多久」有两种常见口径，必须挑一个并说明为什么：

A. 整 24 小时地板（floor(elapsed/86400)）——与时区无关，跨零点只算几分钟；
B. 业务日历日差（业务时区的本地日期相减）——跨本地零点即 +1 天。

本单取 **B**。理由：商机阶段停留时长进的是按「结算日」出数的报表
（日报/周报按业务时区某一天切分），结算日边界即本地零点；若用 A，
23:50 进入的阶段在次日 00:10 的日报里仍然是「0 天」，与业务口径不符。
代价是当天 23:59→00:01 记为 1 天（不足 24 小时），这一点在 README 与
solution 文档里明说，并有用例固定。

时区只影响「日」的切分，不影响时刻本身：所有入库时间戳都是 UTC。
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.clock import utcnow
from app.settings import business_tz


def to_business_timezone(moment: datetime) -> datetime:
    """把任意时刻换算到业务时区；naive 输入按 UTC 解释（不猜本地时区）。"""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(business_tz())


def business_date(moment: datetime) -> date:
    """该时刻落在业务时区的哪个结算日。"""
    return to_business_timezone(moment).date()


def days_between(start: datetime, end: datetime) -> int:
    """两个时刻之间跨越的业务结算日数（口径 B），未来时间钳到 0。

    - 同一天内（无论相隔 1 分钟还是 23 小时）→ 0
    - 跨本地零点 → 1
    - 整 N 个 24 小时（业务时区）→ N
    """
    delta = (business_date(end) - business_date(start)).days
    return delta if delta > 0 else 0


def today(now: datetime | None = None) -> date:
    return business_date(now or utcnow())


def iso_utc(moment: datetime | None) -> str | None:
    """对外时间戳统一成 UTC ISO8601，避免同一份数据因库会话语时而变形。"""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).isoformat()
