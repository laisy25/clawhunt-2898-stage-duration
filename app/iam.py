"""身份与权限 —— S2-IAM 的契约桩。

真 IAM 未就绪，这里只读出请求头并就地判定，**不校验 token、不查角色表**：

    X-Actor-Id           调用者 UUID（缺失 → 401 actor_required）
    X-Org-Id             数据归属组织（缺失 → 401 actor_required）
    X-Actor-Permissions  逗号分隔的权限码，如 ``crm.opportunity.read``
    X-Actor-Roles        逗号分隔的角色码（仅回显，不参与判定）
    X-Site-Id            可选站点

接真 IAM 时替换 ``resolve_principal`` 与 ``ensure`` 两处，``Principal`` 契约
不变，路由与服务的鉴权调用点不动。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header

from app.errors import forbidden, invalid_request, unauthenticated

PERMISSION_READ = "crm.opportunity.read"
PERMISSION_WRITE = "crm.opportunity.write"
PERMISSION_MERGE = "crm.opportunity.merge"


@dataclass(frozen=True)
class Principal:
    actor_id: uuid.UUID
    org_id: uuid.UUID
    permissions: frozenset[str]
    roles: tuple[str, ...] = ()
    site_id: uuid.UUID | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions


def _split(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _uuid_header(raw: str | None, header_name: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError) as exc:
        raise invalid_request(
            f"{header_name} 必须是 UUID",
            {"header": header_name, "value": raw},
        ) from exc


def resolve_principal(
    x_actor_id: Annotated[str | None, Header(alias="X-Actor-Id")] = None,
    x_org_id: Annotated[str | None, Header(alias="X-Org-Id")] = None,
    x_actor_permissions: Annotated[str | None, Header(alias="X-Actor-Permissions")] = None,
    x_actor_roles: Annotated[str | None, Header(alias="X-Actor-Roles")] = None,
    x_site_id: Annotated[str | None, Header(alias="X-Site-Id")] = None,
) -> Principal:
    if not x_actor_id:
        raise unauthenticated("缺少 X-Actor-Id")
    if not x_org_id:
        raise unauthenticated("缺少 X-Org-Id")
    return Principal(
        actor_id=_uuid_header(x_actor_id, "X-Actor-Id"),
        org_id=_uuid_header(x_org_id, "X-Org-Id"),
        permissions=frozenset(_split(x_actor_permissions)),
        roles=_split(x_actor_roles),
        site_id=_uuid_header(x_site_id, "X-Site-Id") if x_site_id else None,
    )


def ensure(principal: Principal, permission: str) -> None:
    if not principal.can(permission):
        raise forbidden(permission)


def requires(permission: str):
    """依赖工厂：先鉴权后查库，越权不泄露资源是否存在。"""

    def dependency(principal: Annotated[Principal, Depends(resolve_principal)]) -> Principal:
        ensure(principal, permission)
        return principal

    return dependency
