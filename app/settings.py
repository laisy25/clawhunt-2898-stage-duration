"""运行期配置：只从环境变量读取，不落文件、不写死密钥。

约定：
- ``CRM_DATABASE_URL``        PostgreSQL DSN（必填，无默认值）
- ``CRM_BUSINESS_TZ``         业务时区（结算日边界据此判定），默认 Asia/Shanghai
- ``APP_TIMEZONE``            业务时区的兼容别名（``CRM_BUSINESS_TZ`` 优先）
- ``CRM_IAM_MODE``            身份来源，本单只有 stub；非 stub 启动即报错
- ``CRM_NOW``                 冻结时钟（RFC3339），仅测试/演示用；空表示走真实时钟
"""

from __future__ import annotations

import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_BUSINESS_TZ = "Asia/Shanghai"
DEFAULT_IAM_MODE = "stub"


class ConfigurationError(RuntimeError):
    """配置缺失或非法：启动阶段直接失败，不带病运行。"""


def database_url() -> str:
    raw = (os.environ.get("CRM_DATABASE_URL") or "").strip()
    if not raw:
        raise ConfigurationError(
            "CRM_DATABASE_URL 未设置；示例 postgresql+psycopg://crm2898_app@127.0.0.1:5432/crm2898"
        )
    return raw


def business_tz_name() -> str:
    """业务时区名：``CRM_BUSINESS_TZ`` 优先，``APP_TIMEZONE`` 为兼容别名。"""
    for key in ("CRM_BUSINESS_TZ", "APP_TIMEZONE"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            return raw
    return DEFAULT_BUSINESS_TZ


def business_tz() -> ZoneInfo:
    name = business_tz_name()
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError as exc:  # pragma: no cover - 只在环境脏时触发
        raise ConfigurationError(f"CRM_BUSINESS_TZ 不是合法 IANA 时区：{name}") from exc


def iam_mode() -> str:
    return (os.environ.get("CRM_IAM_MODE") or DEFAULT_IAM_MODE).strip().lower()


def assert_supported_mode() -> None:
    mode = iam_mode()
    if mode != "stub":
        raise ConfigurationError(
            f"CRM_IAM_MODE={mode!r} 不支持：本单只交付 IAM 契约桩，接入真 IAM 后替换 app/iam.py"
        )
