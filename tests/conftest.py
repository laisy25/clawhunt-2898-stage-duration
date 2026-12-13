"""测试夹具：真 PostgreSQL，无 SQLite、无 mock 数据库。

两套连接：超级用户（建库/迁移/授权/断言行）与应用角色（跑 API）。用应用角色
跑接口意味着「默认权限不够」的用法会当场暴露，比如删除历史行。

测试库名、端口、角色都可用环境变量覆盖，默认 127.0.0.1:5459。
"""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PG_HOST = os.environ.get("CRM_TEST_PG_HOST", "127.0.0.1")
PG_PORT = int(os.environ.get("CRM_TEST_PG_PORT", "5459"))
ADMIN_POSTGRES = (
    os.environ.get("CRM_TEST_ADMIN_DSN")
    or f"postgresql+psycopg://postgres@{PG_HOST}:{PG_PORT}/postgres"
)
TEST_DB = os.environ.get("CRM_TEST_DB", "crm2898")
MIG_DB = os.environ.get("CRM_TEST_MIG_DB", "crm2898_mig")
APP_ROLE = os.environ.get("CRM_APP_ROLE", "crm2898_app")

TEST_DSN = f"postgresql+psycopg://{APP_ROLE}@{PG_HOST}:{PG_PORT}/{TEST_DB}"
ADMIN_DSN = f"postgresql+psycopg://postgres@{PG_HOST}:{PG_PORT}/{TEST_DB}"
MIG_DSN = f"postgresql+psycopg://postgres@{PG_HOST}:{PG_PORT}/{MIG_DB}"

# 必须在导入 app 之前把运行期配置摆好
os.environ["CRM_DATABASE_URL"] = TEST_DSN
os.environ["CRM_BUSINESS_TZ"] = "Asia/Shanghai"
os.environ["CRM_IAM_MODE"] = "stub"
os.environ.pop("CRM_NOW", None)

from app.provision import admin_connect, ensure_database, ensure_role, grant_privileges  # noqa: E402

BUSINESS_TZ = ZoneInfo("Asia/Shanghai")
BASE = datetime(2026, 3, 1, 9, 0, tzinfo=BUSINESS_TZ)

ORG_A = uuid.UUID("11111111-1111-4111-8111-111111111111")
ORG_B = uuid.UUID("22222222-2222-4222-8222-222222222222")
ACTOR = uuid.UUID("33333333-3333-4333-8333-333333333333")
OTHER_ACTOR = uuid.UUID("44444444-4444-4444-8444-444444444444")

READ = "crm.opportunity.read"
WRITE = "crm.opportunity.write"
MERGE = "crm.opportunity.merge"


def t(days: int = 0, hours: int = 0, minutes: int = 0, seconds: int = 0) -> datetime:
    """相对 BASE 的时刻。"""
    return BASE + timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


def freeze(moment: datetime) -> None:
    os.environ["CRM_NOW"] = moment.isoformat()


def unfreeze() -> None:
    os.environ.pop("CRM_NOW", None)


def alembic_cli(*args: str, dsn: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env={**os.environ, "CRM_DATABASE_URL": dsn, "CRM_NOW": ""},
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
    )


@pytest.fixture(scope="session", autouse=True)
def provision() -> SimpleNamespace:
    with admin_connect(ADMIN_POSTGRES) as conn:
        ensure_role(conn, APP_ROLE)
        ensure_database(conn, TEST_DB, reset=True)

    migrated = alembic_cli("upgrade", "head", dsn=ADMIN_DSN)
    assert migrated.returncode == 0, migrated.stderr

    grants = grant_privileges(ADMIN_DSN, APP_ROLE)
    return SimpleNamespace(grants=grants)


@pytest.fixture(scope="session")
def admin_engine():
    engine = create_engine(ADMIN_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine():
    engine = create_engine(TEST_DSN, future=True)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables(admin_engine):
    """每个用例前清空两张业务表并重置自增 seq；时钟回到真实时间。"""
    unfreeze()
    with admin_engine.begin() as conn:
        conn.execute(text("TRUNCATE crm_change_log, crm_opportunity RESTART IDENTITY CASCADE"))
    yield
    unfreeze()


@pytest.fixture
def client(app_engine):
    from app.db import get_session
    from app.main import app

    session_factory = sessionmaker(bind=app_engine, expire_on_commit=False, future=True)

    def override_session():
        session = session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    app.dependency_overrides[get_session] = override_session
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture
def db_session(app_engine):
    """应用角色的会话：用于直接调用 record_change 契约。"""
    session_factory = sessionmaker(bind=app_engine, expire_on_commit=False, future=True)
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


class Api:
    """带默认身份头的调用封装；断言失败时把响应体打出来。"""

    def __init__(self, client: TestClient, *, org=ORG_A, actor=ACTOR, permissions=None) -> None:
        self.client = client
        self.org = org
        self.actor = actor
        self.permissions = tuple(permissions) if permissions is not None else (READ, WRITE, MERGE)

    def headers(self, **overrides) -> dict[str, str]:
        headers = {
            "X-Actor-Id": str(self.actor),
            "X-Org-Id": str(self.org),
            "X-Actor-Permissions": ",".join(self.permissions),
            "X-Actor-Roles": "crm_admin",
        }
        for key, value in overrides.items():
            if value is None:
                headers.pop(key, None)
            else:
                headers[key] = value
        return headers

    def with_permissions(self, *permissions: str) -> "Api":
        return Api(self.client, org=self.org, actor=self.actor, permissions=permissions)

    # ---- 写 ----

    def create(self, **fields) -> dict:
        payload = {"name": "虚构会员企业 A 扩租商机"}
        payload.update(fields)
        response = self.client.post(
            "/api/crm/opportunities", json=payload, headers=self.headers()
        )
        assert response.status_code == 201, response.text
        return response.json()

    def patch(self, opportunity_id: str, *, at: datetime | None = None, **fields):
        if at is not None:
            freeze(at)
        response = self.client.patch(
            f"/api/crm/opportunities/{opportunity_id}",
            json=fields,
            headers=self.headers(),
        )
        return response

    def set_stage(self, opportunity_id: str, stage: str, *, at=None, reason=None):
        response = self.patch(opportunity_id, at=at, stage=stage, reason=reason)
        assert response.status_code == 200, response.text
        return response

    def set_amount(self, opportunity_id: str, amount_fen: int, *, at=None, reason=None):
        response = self.patch(
            opportunity_id,
            at=at,
            expected_first_year_amount_fen=amount_fen,
            reason=reason,
        )
        assert response.status_code == 200, response.text
        return response

    def merge(self, main_id: str, sources: list[str], *, at=None, reason=None):
        if at is not None:
            freeze(at)
        return self.client.post(
            f"/api/crm/opportunities/{main_id}/merge",
            json={"source_ids": sources, "reason": reason},
            headers=self.headers(),
        )

    # ---- 读 ----

    def detail(self, opportunity_id: str) -> dict:
        response = self.client.get(
            f"/api/crm/opportunities/{opportunity_id}", headers=self.headers()
        )
        assert response.status_code == 200, response.text
        return response.json()

    def stage_history(self, opportunity_id: str, *, at=None) -> list[dict]:
        if at is not None:
            freeze(at)
        response = self.client.get(
            f"/api/crm/opportunities/{opportunity_id}/stage-history", headers=self.headers()
        )
        assert response.status_code == 200, response.text
        return response.json()

    def history(self, opportunity_id: str, **params):
        return self.client.get(
            f"/api/crm/opportunities/{opportunity_id}/history",
            params=params,
            headers=self.headers(),
        )

    def items(self, opportunity_id: str, **params) -> list[dict]:
        response = self.history(opportunity_id, **params)
        assert response.status_code == 200, response.text
        return response.json()["items"]


@pytest.fixture
def api(client) -> Api:
    return Api(client)


@pytest.fixture
def raw(admin_engine):
    """直接写历史行：模拟真组件写入的行、遗留数据、越权尝试。"""

    def insert_change(
        *,
        object_id,
        occurred_at: datetime,
        action: str = "update",
        before=None,
        after=None,
        actor=ACTOR,
        reason=None,
        org=ORG_A,
        changes=None,
        operation_id=None,
        object_type: str = "crm_opportunity",
    ) -> uuid.UUID:
        from app.models import CrmChangeLog

        with admin_engine.begin() as conn:
            row_id = conn.execute(
                insert(CrmChangeLog)
                .values(
                    org_id=org,
                    object_type=object_type,
                    object_id=object_id,
                    action=action,
                    before=before,
                    after=after,
                    changes=changes if changes is not None else [],
                    actor_id=actor,
                    reason=reason,
                    operation_id=operation_id,
                    occurred_at=occurred_at,
                )
                .returning(CrmChangeLog.id)
            ).scalar_one()
        return row_id

    def count_rows(object_id=None) -> int:
        from app.models import CrmChangeLog

        with admin_engine.connect() as conn:
            if object_id is None:
                return conn.execute(text("SELECT count(*) FROM crm_change_log")).scalar_one()
            return conn.execute(
                text("SELECT count(*) FROM crm_change_log WHERE object_id = :oid"),
                {"oid": str(object_id)},
            ).scalar_one()

    def soft_delete(opportunity_id) -> None:
        with admin_engine.begin() as conn:
            conn.execute(
                text("UPDATE crm_opportunity SET deleted_at = now() WHERE id = :oid"),
                {"oid": str(opportunity_id)},
            )

    def delete_change(object_id, action: str | None = None) -> int:
        """删历史行：模拟遗留数据/坏数据（应用角色无此权限，必须走超级用户）。"""
        sql = "DELETE FROM crm_change_log WHERE object_id = :oid"
        params = {"oid": str(object_id)}
        if action is not None:
            sql += " AND action = :action"
            params["action"] = action
        with admin_engine.begin() as conn:
            result = conn.execute(text(sql), params)
            return result.rowcount

    def scalar(sql: str, params: dict | None = None):
        with admin_engine.connect() as conn:
            return conn.execute(text(sql), params or {}).scalar_one_or_none()

    return SimpleNamespace(
        insert_change=insert_change,
        count_rows=count_rows,
        soft_delete=soft_delete,
        delete_change=delete_change,
        scalar=scalar,
    )
