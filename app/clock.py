"""时钟。

「停留到今天」的今天必须可注入，否则 days_in_stage 无法被冻结时间测试。
实现方式是环境变量 ``CRM_NOW``（RFC3339，带偏移）；未设置时走系统 UTC 时钟。
所有对外时间戳一律 timezone-aware UTC，展示/结算日换算交给 app.timeutil。
"""

from __future__ import annotations

import os
from datetime import datetime, timezone


def parse_rfc3339(raw: str) -> datetime:
    """解析 RFC3339；``Z`` 结尾等价 UTC。naive 输入按 UTC 处理（明确不猜本地时区）。"""
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def utcnow() -> datetime:
    raw = (os.environ.get("CRM_NOW") or "").strip()
    if raw:
        return parse_rfc3339(raw)
    return datetime.now(timezone.utc)
