"""变更历史查询：游标分页（keyset）。

不用 OFFSET：历史是追加写的，翻页过程中新增行会把 OFFSET 页挤乱、出现重复
行。这里用 ``(occurred_at, seq)`` 做行值比较（PostgreSQL 原生支持），
``seq`` 是 BIGINT Identity，保证同一时刻也不会漏行或重行。

游标 = base64url("occurred_at ISO|seq")，对调用方不透明；解析失败返回
400 ``invalid_cursor`` 而不是悄悄从头开始。
"""

from __future__ import annotations

import base64
import binascii
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.errors import bad_request
from app.fields import changes_from_snapshots
from app.models import CrmChangeLog
from app.timeutil import iso_utc

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def encode_cursor(occurred_at: datetime, seq: int) -> str:
    raw = f"{occurred_at.astimezone(timezone.utc).isoformat()}|{seq}"
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(token: str) -> tuple[datetime, int]:
    try:
        padded = token + "=" * (-len(token) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        moment_text, _, seq_text = raw.rpartition("|")
        moment = datetime.fromisoformat(moment_text)
        if moment.tzinfo is None:
            raise ValueError("cursor 时间戳必须带时区")
        seq = int(seq_text)
    except (binascii.Error, UnicodeDecodeError, ValueError, TypeError) as exc:
        raise bad_request("invalid_cursor", "游标不合法，请使用上一页返回的 next_cursor", {"cursor": token}) from exc
    return moment.astimezone(timezone.utc), seq


def _row_changes(row: CrmChangeLog) -> list[dict[str, Any]]:
    stored = row.changes or []
    if stored:
        return list(stored)
    if row.action == "update":
        return changes_from_snapshots(row.before, row.after)
    return []


def serialize_history_item(row: CrmChangeLog) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "seq": row.seq,
        "action": row.action,
        "occurred_at": iso_utc(row.occurred_at),
        "actor_id": str(row.actor_id) if row.actor_id else None,
        "reason": row.reason,
        "operation_id": str(row.operation_id) if row.operation_id else None,
        "changes": _row_changes(row),
        "before": row.before,
        "after": row.after,
    }


def fetch_history_page(
    session: Session,
    org_id: uuid.UUID,
    object_type: str,
    object_id: uuid.UUID,
    *,
    limit: int = DEFAULT_LIMIT,
    cursor: str | None = None,
) -> dict[str, Any]:
    if limit < 1 or limit > MAX_LIMIT:
        raise bad_request(
            "invalid_limit",
            f"limit 必须在 1..{MAX_LIMIT} 之间",
            {"limit": limit, "max": MAX_LIMIT},
        )

    stmt = (
        select(CrmChangeLog)
        .where(
            CrmChangeLog.org_id == org_id,
            CrmChangeLog.object_type == object_type,
            CrmChangeLog.object_id == object_id,
        )
        .order_by(CrmChangeLog.occurred_at.desc(), CrmChangeLog.seq.desc())
        .limit(limit + 1)
    )
    if cursor:
        moment, seq = decode_cursor(cursor)
        stmt = stmt.where(tuple_(CrmChangeLog.occurred_at, CrmChangeLog.seq) < tuple_(moment, seq))

    rows = list(session.scalars(stmt))
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = None
    if has_more and page:
        last = page[-1]
        next_cursor = encode_cursor(last.occurred_at, last.seq)

    return {
        "items": [serialize_history_item(row) for row in page],
        "next_cursor": next_cursor,
        "limit": limit,
    }
