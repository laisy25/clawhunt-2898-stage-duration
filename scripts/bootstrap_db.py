"""一键开户：建角色 → 建库 → 迁移 → 授权。

    python scripts/bootstrap_db.py --admin-dsn "postgresql+psycopg://postgres@127.0.0.1:5432/postgres" \
        --db crm2898 --role crm2898_app --password "$CRM_APP_PASSWORD" --reset

生产上 DBA 只做「建角色 + 建库」，应用侧只跑 ``alembic upgrade head``；
``--grant-only`` 用于迁移之后补授权（新库/新表时需要）。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.provision import (  # noqa: E402
    admin_connect,
    ensure_app_database,
    ensure_role,
    grant_privileges,
)


def _dsn_for(db_name: str, role: str, host: str, port: int) -> str:
    return f"postgresql+psycopg://{role}@{host}:{port}/{db_name}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="建角色/建库/迁移/授权")
    parser.add_argument("--admin-dsn", default=os.environ.get("CRM_BOOTSTRAP_ADMIN_DSN", ""))
    parser.add_argument("--db", default=os.environ.get("CRM_DB_NAME", "crm2898"))
    parser.add_argument("--role", default=os.environ.get("CRM_APP_ROLE", "crm2898_app"))
    parser.add_argument("--password", default=os.environ.get("CRM_APP_PASSWORD", ""))
    parser.add_argument("--host", default=os.environ.get("CRM_DB_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("CRM_DB_PORT", "5432")))
    parser.add_argument("--reset", action="store_true", help="先 DROP 目标库（仅本地/测试）")
    parser.add_argument("--grant-only", action="store_true", help="只补授权，不建库不迁移")
    args = parser.parse_args(argv)

    if not args.admin_dsn:
        print("缺少 --admin-dsn 或 CRM_BOOTSTRAP_ADMIN_DSN", file=sys.stderr)
        return 2

    if not args.grant_only:
        with admin_connect(args.admin_dsn) as conn:
            ensure_role(conn, args.role, args.password or None)
            print(f"role: {args.role} ok")
        ensure_app_database(args.admin_dsn, args.db, reset=args.reset)
        print(f"database: {args.db} ok")

        env = dict(os.environ)
        env["CRM_DATABASE_URL"] = _dsn_for(args.db, args.role, args.host, args.port)
        # 迁移用管理连接跑（应用角色没有 DDL 权限），迁移完成后再授权
        admin_db_dsn = args.admin_dsn.rsplit("/", 1)[0] + f"/{args.db}"
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env={**env, "CRM_DATABASE_URL": admin_db_dsn, "PYTHONIOENCODING": "utf-8"},
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
        )
        print(result.stdout.strip())
        if result.returncode != 0:
            print(result.stderr.strip(), file=sys.stderr)
            return result.returncode
        print("alembic upgrade head: ok")

    db_dsn = args.admin_dsn.rsplit("/", 1)[0] + f"/{args.db}"
    info = grant_privileges(db_dsn, args.role)
    for item in info["table_grants"]:
        print(f"grant: {item['table']} -> {item['privileges']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
