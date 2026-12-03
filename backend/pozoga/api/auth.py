"""Logowanie, konto bieżące, konta (admin), dziennik zmian; middleware sesji i CSRF."""
from __future__ import annotations

import secrets

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import auth

router = APIRouter(prefix="/api/auth")
OPEN = {"/api/health", "/api/auth/login", "/api/auth/me", "/api/auth/logout"}


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _secure(request: Request) -> bool:
    return request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"


async def middleware(request: Request, call_next):
    """Przy POZOGA_AUTH=1: /api/* wymaga sesji (poza OPEN), zapisy wymagają zgodnego tokenu CSRF."""
    path = request.url.path
    if not auth.enabled() or not path.startswith("/api/"):
        return await call_next(request)
    user = auth.session_user(request.cookies.get(auth.COOKIE))
    if path not in OPEN:
        if user is None:
            return JSONResponse({"detail": "Wymagane zalogowanie"}, status_code=401)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            c, h = request.cookies.get(auth.CSRF_COOKIE), request.headers.get(auth.CSRF_HEADER)
            if not c or not h or not secrets.compare_digest(c, h):
                return JSONResponse({"detail": "Brak lub błędny token CSRF"}, status_code=403)
    tok = auth.set_context(user, client_ip(request))
    try:
        return await call_next(request)
    finally:
        auth.reset_context(tok)


def require(perm: str) -> dict | None:
    """Uprawnienie do zapisu. Przy POZOGA_AUTH=0 — brak kont: przepuszcza (zwraca None)."""
    if not auth.enabled():
        return None
    u = auth.current()
    if u is None:
        raise HTTPException(401, "Wymagane zalogowanie")
    if not auth.can(u, perm):
        raise HTTPException(403, f"Rola „{auth.ROLES.get(u['role'], u['role'])}” nie ma uprawnienia do tej operacji")
    return u


def require_area(u: dict | None, target: str | None) -> None:
    if u is None:
        return
    from .area import ancestors
    if not auth.in_area(u["area_id"], target, ancestors):
        raise HTTPException(403, "Obiekt spoza obszaru Twojego konta — tylko odczyt")


# ------------------------------------------------------------------ endpointy
class LoginIn(BaseModel):
    login: str = Field(max_length=80)
    password: str = Field(max_length=200)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response):
    auth.ensure()
    try:
        token, u = auth.login(body.login, body.password, client_ip(request))
    except PermissionError as e:
        raise HTTPException(401, str(e)) from e
    sec = _secure(request)
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="strict", secure=sec, max_age=auth.SESSION_H * 3600, path="/")
    response.set_cookie(auth.CSRF_COOKIE, secrets.token_urlsafe(24), httponly=False, samesite="strict", secure=sec,
                        max_age=auth.SESSION_H * 3600, path="/")
    return {"user": auth.public(u)}


@router.post("/logout")
def logout(request: Request, response: Response):
    auth.logout(request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE, path="/")
    response.delete_cookie(auth.CSRF_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    """Bieżące konto; `auth: false` — instancja bez kont (tryb deweloperski)."""
    if not auth.enabled():
        return {"auth": False, "user": None}
    u = auth.session_user(request.cookies.get(auth.COOKIE))
    return {"auth": True, "user": auth.public(u), "roles": auth.ROLES}


class UserIn(BaseModel):
    login: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=10, max_length=200)
    role: str
    name: str = Field(min_length=2, max_length=120)
    unit: str | None = Field(default=None, max_length=120)
    area_id: str = Field(default="pl", max_length=40)


class UserPatch(BaseModel):
    active: bool | None = None
    password: str | None = Field(default=None, min_length=10, max_length=200)


@router.get("/users")
def users():
    require("users")
    return auth.list_users()


@router.post("/users")
def add_user(body: UserIn):
    require("users")
    from .area import unit
    unit(body.area_id)                              # 404 dla nieznanego obszaru
    try:
        u = auth.create_user(body.login, body.password, body.role, body.name, body.unit, body.area_id)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except Exception as e:  # noqa: BLE001 — np. login zajęty
        raise HTTPException(409, "Login zajęty") from e
    auth.audit("user_create", "user", u["login"], {"role": u["role"], "area_id": u["area_id"]}, area_id=u["area_id"])
    return auth.public(u)


@router.patch("/users/{login}")
def patch_user(login: str, body: UserPatch):
    me_ = require("users")
    if body.active is not None:
        if me_ and me_["login"] == login.lower() and not body.active:
            raise HTTPException(422, "Nie można wyłączyć własnego konta")
        auth.set_active(login, body.active)
    if body.password:
        auth.set_password(login, body.password)
    auth.audit("user_update", "user", login.lower(),
               {k: v for k, v in {"active": body.active, "password": "zmienione" if body.password else None}.items() if v is not None})
    return {"ok": True}


@router.get("/audit")
def audit_log(object_type: str | None = None, object_id: str | None = None, login: str | None = None,
              since: str | None = None, limit: int = 200):
    u = require("audit")
    from .area import ancestors
    area = u["area_id"] if u and u["role"] != "admin" else None
    return {"rows": auth.log_rows(object_type, object_id, login, since, area, ancestors, min(limit, 1000),
                                 viewer=u["login"] if u else None),
            "chain": auth.verify_chain(), "actions": auth.ACTIONS}


@router.get("/audit/verify")
def audit_verify():
    require("audit")
    return auth.verify_chain()
