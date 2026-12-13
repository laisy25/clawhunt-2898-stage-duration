"""数据库引擎与会话。

同步 SQLAlchemy 2（psycopg3 驱动）。DSN 只来自环境变量，见 app.settings。
测试通过 FastAPI 依赖覆盖注入自己的会话工厂，不改这里的分支逻辑。
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.settings import database_url


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(
        database_url(),
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        future=True,
    )


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False, future=True)


def get_session() -> Iterator[Session]:
    """FastAPI 依赖：一个请求一个事务，异常即回滚。"""
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def reset_engine_cache() -> None:
    """仅供测试在切换 DSN 后重建引擎。"""
    get_engine.cache_clear()
    _session_factory.cache_clear()
