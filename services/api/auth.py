"""Authentication and Role-Based Access Control (RBAC) dependencies."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, Request

from .config import Settings
from .security import verify_access_token
from .store import DEFAULT_TENANT, Store

ROLE_RANK = {"viewer": 1, "reviewer": 2, "admin": 3}


@dataclass(frozen=True)
class Principal:
    user_id: str
    tenant_id: str
    role: str
    email: str
    auth_type: str  # "local" | "jwt" | "api_key"
    jti: str | None = None
    exp: int | None = None


def local_principal() -> Principal:
    return Principal(
        user_id="local-user",
        tenant_id=DEFAULT_TENANT,
        role="admin",
        email="local@faultlens.invalid",
        auth_type="local",
    )


def resolve_principal(request: Request, store: Store, settings: Settings) -> Principal:
    """Resolve authenticated principal from Bearer JWT or X-API-Key, with explicit local mode."""
    auth_header = request.headers.get("authorization", "").strip()
    api_key = request.headers.get("x-api-key", "").strip()

    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
            raise HTTPException(401, "Invalid Authorization header")
        token = parts[1].strip()
        try:
            payload = verify_access_token(token, settings.jwt_secret)
        except ValueError as exc:
            raise HTTPException(401, str(exc)) from exc
        jti = payload.get("jti")
        if isinstance(jti, str) and store.is_token_revoked(jti):
            raise HTTPException(401, "Token has been revoked")
        role = payload["role"]
        if role not in ROLE_RANK:
            raise HTTPException(401, "Invalid token role")
        return Principal(
            user_id=payload["sub"],
            tenant_id=payload["tenant_id"],
            role=role,
            email=payload.get("email", ""),
            auth_type="jwt",
            jti=jti if isinstance(jti, str) else None,
            exp=int(payload["exp"]) if isinstance(payload.get("exp"), (int, float)) else None,
        )

    if api_key:
        record = store.verify_api_key(api_key)
        if not record:
            raise HTTPException(401, "Invalid or revoked API key")
        return Principal(
            user_id=record["user_id"],
            tenant_id=record["tenant_id"],
            role=record["role"],
            email=f"apikey:{record['name']}",
            auth_type="api_key",
        )

    if settings.auth_mode == "local":
        return local_principal()

    raise HTTPException(401, "Authentication required")


def require_role(principal: Principal, minimum: str) -> None:
    if ROLE_RANK.get(principal.role, 0) < ROLE_RANK[minimum]:
        raise HTTPException(403, f"Requires {minimum} role")

