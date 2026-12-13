"""FastAPI 应用装配。

启动即校验配置：缺 ``CRM_DATABASE_URL``、业务时区非法或 IAM 模式不是 stub
时直接失败，不带病运行。
"""

from __future__ import annotations

import logging

from fastapi import FastAPI

from app.errors import install_error_handlers
from app.router import health_router, router
from app.settings import assert_supported_mode, business_tz, business_tz_name, database_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app() -> FastAPI:
    assert_supported_mode()
    database_url()
    business_tz()
    application = FastAPI(
        title="会员空间平台 · CRM 商机阶段历程",
        version="1.0.0",
        description=(
            "S2-CRM-046：商机字段留痕与阶段历程接口。"
            "阶段历程从 crm_change_log 推导；金额变化 ≥20% 标记 significant。"
        ),
    )
    install_error_handlers(application)
    application.include_router(router)
    application.include_router(health_router)
    application.state.business_tz_name = business_tz_name()
    return application


app = create_app()
