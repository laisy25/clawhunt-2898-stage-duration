"""迁移三步：upgrade head → downgrade -1 → upgrade head，外加 alembic check。

每个用例用一个独立的一次性库（子进程跑真 CLI），所以不依赖用例执行顺序；
降级是真的删表、再升级是真的重建。
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.provision import admin_connect, drop_database, ensure_database
from tests.conftest import ADMIN_POSTGRES, MIG_DB, alembic_cli


def _admin_dsn_for(db_name: str) -> str:
    return ADMIN_POSTGRES.rsplit("/", 1)[0] + f"/{db_name}"


@pytest.fixture
def fresh_db():
    name = f"{MIG_DB}_{uuid.uuid4().hex[:8]}"
    with admin_connect(ADMIN_POSTGRES) as conn:
        ensure_database(conn, name)
    engine = create_engine(_admin_dsn_for(name), future=True)
    try:
        yield name, engine
    finally:
        engine.dispose()
        with admin_connect(ADMIN_POSTGRES) as conn:
            drop_database(conn, name)


def _run(*args: str, db: str):
    result = alembic_cli(*args, dsn=_admin_dsn_for(db))
    assert result.returncode == 0, f"{args} 失败：\nSTDOUT {result.stdout}\nSTDERR {result.stderr}"
    return result


def test_migration_three_steps(fresh_db):
    db, engine = fresh_db
    upgrade = _run("upgrade", "head", db=db)
    assert "2898a1" in (upgrade.stdout + upgrade.stderr)

    assert {"crm_opportunity", "crm_change_log", "alembic_version"} <= set(
        inspect(engine).get_table_names()
    )

    downgrade = _run("downgrade", "-1", db=db)
    assert "2898a1" in (downgrade.stdout + downgrade.stderr)
    after_downgrade = set(inspect(engine).get_table_names())
    assert "crm_opportunity" not in after_downgrade
    assert "crm_change_log" not in after_downgrade

    second_upgrade = _run("upgrade", "head", db=db)
    assert "2898a1" in (second_upgrade.stdout + second_upgrade.stderr)
    assert {"crm_opportunity", "crm_change_log"} <= set(inspect(engine).get_table_names())

    check = _run("check", db=db)
    assert "No new upgrade operations detected" in (check.stdout + check.stderr)

    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "2898a1"


def test_schema_matches_model_expectations(fresh_db):
    db, engine = fresh_db
    _run("upgrade", "head", db=db)
    inspector = inspect(engine)

    columns = {col["name"] for col in inspector.get_columns("crm_opportunity")}
    assert {
        "id",
        "org_id",
        "site_id",
        "name",
        "owner_user_id",
        "stage",
        "win_probability",
        "expected_first_year_amount_fen",
        "membership_tier",
        "space_type",
        "seats_needed",
        "area_sqm",
        "expected_move_in_date",
        "expected_close_date",
        "lost_reason",
        "closed_at",
        "force_reason",
        "created_at",
        "created_by",
        "updated_at",
        "deleted_at",
    } <= columns

    change_columns = {col["name"] for col in inspector.get_columns("crm_change_log")}
    assert {
        "id",
        "seq",
        "org_id",
        "site_id",
        "object_type",
        "object_id",
        "action",
        "before",
        "after",
        "changes",
        "actor_id",
        "reason",
        "operation_id",
        "occurred_at",
        "created_at",
        "created_by",
        "updated_at",
        "deleted_at",
    } <= change_columns

    indexes = {index["name"] for index in inspector.get_indexes("crm_change_log")}
    assert {"ix_crm_change_log_object", "ix_crm_change_log_operation"} <= indexes
    opportunity_indexes = {index["name"] for index in inspector.get_indexes("crm_opportunity")}
    assert {"ix_crm_opportunity_org_stage", "ix_crm_opportunity_org_deleted"} <= opportunity_indexes

    # seq 是 Identity：不传也有值，且单调递增
    with engine.begin() as conn:
        for _ in range(2):
            conn.execute(
                text(
                    "INSERT INTO crm_change_log (org_id, object_type, object_id, action) "
                    "VALUES (gen_random_uuid(), 'crm_opportunity', gen_random_uuid(), 'create')"
                )
            )
        seqs = conn.execute(text("SELECT seq FROM crm_change_log ORDER BY seq")).scalars().all()
    assert seqs == [1, 2]


def test_schema_rejects_invalid_stage(fresh_db):
    db, engine = fresh_db
    _run("upgrade", "head", db=db)
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO crm_opportunity (org_id, name, stage) "
                    "VALUES (gen_random_uuid(), '虚构商机', 'qualified')"
                )
            )


def test_change_log_rejects_unknown_action(fresh_db):
    db, engine = fresh_db
    _run("upgrade", "head", db=db)
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO crm_change_log (org_id, object_type, object_id, action) "
                    "VALUES (gen_random_uuid(), 'crm_opportunity', gen_random_uuid(), 'rename')"
                )
            )


def test_migration_requires_dsn(monkeypatch):
    """没有 DSN 时迁移直接报配置错误，不做「连默认库」的猜测。"""
    monkeypatch.delenv("CRM_DATABASE_URL", raising=False)
    result = alembic_cli("upgrade", "head", dsn="")
    assert result.returncode != 0
    assert "CRM_DATABASE_URL" in (result.stdout + result.stderr)
