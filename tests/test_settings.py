"""运行期配置：启动校验与业务时区别名。

``create_app`` 必须在启动时就校验 DSN 与时区，而不是等到第一个请求；
``APP_TIMEZONE`` 作为 ``CRM_BUSINESS_TZ`` 的兼容别名，两者同时设置时前者优先。
"""

from __future__ import annotations

import pytest

from app.main import create_app
from app.settings import ConfigurationError, business_tz, business_tz_name


def test_create_app_requires_database_url(monkeypatch):
    monkeypatch.delenv("CRM_DATABASE_URL", raising=False)
    with pytest.raises(ConfigurationError, match="CRM_DATABASE_URL"):
        create_app()


def test_app_timezone_alias_is_supported(monkeypatch):
    monkeypatch.delenv("CRM_BUSINESS_TZ", raising=False)
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    assert business_tz_name() == "UTC"
    assert str(business_tz()) == "UTC"


def test_crm_business_tz_wins_over_alias(monkeypatch):
    monkeypatch.setenv("CRM_BUSINESS_TZ", "Asia/Shanghai")
    monkeypatch.setenv("APP_TIMEZONE", "UTC")
    assert business_tz_name() == "Asia/Shanghai"
