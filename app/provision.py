"""数据库开户：建角色、建库、按最小权限授权。

应用角色的权限刻意做窄：

    表 crm_change_log     SELECT, INSERT            （追加写，UPDATE/DELETE 被拒）
    表 crm_opportunity    SELECT, INSERT, UPDATE    （软删除，不授 DELETE）
    序列 crm_change_log_seq_seq  USAGE, SELECT

这样「历史不可篡改」不是靠代码自觉，而是数据库权限兜底。
"""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg import sql

APP_ROLE_DEFAULT = "crm2898_app"
TEST_ADMIN_DSN_DEFAULT = "postgresql+psycopg://postgres@127.0.0.1:5432/postgres"


def _psycopg_dsn(dsn: str) -> str:
    """SQLAlchemy DSN → psycopg DSN（去掉 +psycopg 方言后缀）。"""
    return dsn.replace("postgresql+psycopg://", "postgresql://", 1)


def admin_connect(dsn: str) -> psycopg.Connection:
    conn = psycopg.connect(_psycopg_dsn(dsn), autocommit=True)
    return conn


def database_exists(conn: psycopg.Connection, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        return cur.fetchone() is not None


def drop_database(conn: psycopg.Connection, name: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = {}").format(
                sql.Literal(name)
            )
        )
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))


def ensure_database(conn: psycopg.Connection, name: str, *, reset: bool = False) -> None:
    if reset:
        drop_database(conn, name)
    if not database_exists(conn, name):
        with conn.cursor() as cur:
            cur.execute(
                sql.SQL("CREATE DATABASE {} WITH ENCODING 'UTF8' TEMPLATE template0").format(
                    sql.Identifier(name)
                )
            )


def ensure_role(conn: psycopg.Connection, role: str, password: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
        exists = cur.fetchone() is not None
        if not exists:
            if password:
                cur.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(role), sql.Literal(password)
                    )
                )
            else:
                cur.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))


def ensure_app_database(admin_dsn: str, db_name: str, *, reset: bool = False) -> None:
    with admin_connect(admin_dsn) as conn:
        ensure_database(conn, db_name, reset=reset)


def grant_privileges(db_dsn: str, role: str, *, change_log_table: str = "crm_change_log") -> dict[str, Any]:
    """在目标库内授权；返回实际授予的语句列表，便于 evidence 引用。"""
    statements = [
        sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)),
        sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(
            sql.Identifier(change_log_table), sql.Identifier(role)
        ),
        sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE ON {} FROM {}").format(
            sql.Identifier(change_log_table), sql.Identifier(role)
        ),
        sql.SQL("GRANT SELECT, INSERT, UPDATE ON crm_opportunity TO {}").format(
            sql.Identifier(role)
        ),
        sql.SQL("REVOKE DELETE, TRUNCATE ON crm_opportunity FROM {}").format(sql.Identifier(role)),
    ]
    applied: list[str] = []
    with admin_connect(db_dsn) as conn, conn.cursor() as cur:
        cur.execute("SELECT pg_get_serial_sequence(%s, 'seq')", (change_log_table,))
        row = cur.fetchone()
        sequence_name = row[0] if row else None
        if sequence_name:
            statements.append(
                sql.SQL("GRANT USAGE, SELECT ON SEQUENCE {} TO {}").format(
                    sql.SQL(sequence_name), sql.Identifier(role)
                )
            )
        # 迁移生成的 alembic_version 与应用无关，收掉权限即可
        for statement in statements:
            cur.execute(statement)
            applied.append(statement.as_string(conn))
        cur.execute(
            "SELECT table_name, string_agg(privilege_type, ',' ORDER BY privilege_type) "
            "FROM information_schema.role_table_grants "
            "WHERE grantee = %s AND table_schema = 'public' GROUP BY table_name ORDER BY table_name",
            (role,),
        )
        table_grants = [{"table": name, "privileges": privs} for name, privs in cur.fetchall()]
    return {"statements": applied, "table_grants": table_grants, "role": role}
