"""统一错误信封。

所有失败响应形态固定为：

    {"error": {"code": "<稳定机器码>", "message": "<人读文案>", "details": {...}}}

- HTTP 状态码表达类别，``code`` 表达具体原因，调用方按 ``code`` 分支；
- 未知路由/未知方法也走信封，不返回 FastAPI 默认的 ``{"detail": ...}``；
- 未捕获异常统一 500 ``internal_error``，不泄露堆栈与 SQL。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("crm2898.errors")


class ApiError(Exception):
    """业务错误：由路由/服务层抛出，处理器转成信封。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def envelope(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details or {}}},
    )


# ---- 常用错误构造 ---------------------------------------------------------


def not_found(message: str = "资源不存在") -> ApiError:
    return ApiError(404, "not_found", message)


def forbidden(permission: str, message: str = "缺少所需权限") -> ApiError:
    return ApiError(403, "permission_denied", message, {"required_permission": permission})


def invalid_request(message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(422, "invalid_request", message, details)


def bad_request(code: str, message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(400, code, message, details)


def conflict(code: str, message: str, details: dict[str, Any] | None = None) -> ApiError:
    return ApiError(409, code, message, details)


def unauthenticated(message: str = "缺少调用主体") -> ApiError:
    return ApiError(401, "actor_required", message)


# ---- 处理器 ---------------------------------------------------------------


def _pointer(location: tuple[Any, ...]) -> str:
    parts: list[str] = []
    for item in location:
        if isinstance(item, int):
            parts.append(f"[{item}]")
        else:
            parts.append(f".{item}" if parts else str(item))
    return "".join(parts)


_STATUS_CODES = {
    400: "invalid_request",
    401: "actor_required",
    403: "permission_denied",
    404: "not_found",
    405: "method_not_allowed",
    406: "not_acceptable",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "invalid_request",
    429: "rate_limited",
}


async def _api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return envelope(exc.status_code, exc.code, exc.message, exc.details)


async def _validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {"pointer": _pointer(tuple(err.get("loc", ()))), "message": err.get("msg", "")}
        for err in exc.errors()
    ]
    return envelope(422, "invalid_request", "请求体或参数校验未通过", {"errors": errors})


async def _http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    message = exc.detail if isinstance(exc.detail, str) and exc.detail else code
    return envelope(exc.status_code, code, message)


async def _unhandled_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled error", exc_info=exc)
    return envelope(500, "internal_error", "服务内部错误")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(Exception, _unhandled_handler)
