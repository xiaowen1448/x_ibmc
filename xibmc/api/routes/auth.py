"""本地登录与通用 OIDC/OAuth2 单点登录配置。"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException

from ... import storage

router = APIRouter(prefix="/auth", tags=["auth"])

_KEY = "auth.sso"
_STATES: dict[str, float] = {}
_DEFAULTS = {
    "enabled": False,
    "provider": "企业单点登录",
    "client_id": "",
    "client_secret": "",
    "authorization_url": "",
    "token_url": "",
    "userinfo_url": "",
    "redirect_uri": "",
    "scope": "openid profile email",
    "username_claim": "preferred_username",
    "real_name_claim": "name",
}


def _load() -> dict[str, Any]:
    try:
        saved = json.loads(storage.get_setting(_KEY, "{}"))
    except (TypeError, ValueError):
        saved = {}
    return {**_DEFAULTS, **(saved if isinstance(saved, dict) else {})}


def _public(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "enabled": bool(config.get("enabled")),
        "provider": str(config.get("provider") or _DEFAULTS["provider"]),
        "client_id": str(config.get("client_id") or ""),
        "has_client_secret": bool(config.get("client_secret")),
        "authorization_url": str(config.get("authorization_url") or ""),
        "token_url": str(config.get("token_url") or ""),
        "userinfo_url": str(config.get("userinfo_url") or ""),
        "redirect_uri": str(config.get("redirect_uri") or ""),
        "scope": str(config.get("scope") or _DEFAULTS["scope"]),
        "username_claim": str(config.get("username_claim") or _DEFAULTS["username_claim"]),
        "real_name_claim": str(config.get("real_name_claim") or _DEFAULTS["real_name_claim"]),
    }


@router.get("/sso/config")
async def get_sso_config() -> dict[str, Any]:
    return {"ok": True, "config": _public(_load())}


@router.put("/sso/config")
async def save_sso_config(payload: dict[str, Any]) -> dict[str, Any]:
    current = _load()
    merged = {**current, **payload}
    for key in ("authorization_url", "token_url", "userinfo_url", "redirect_uri"):
        value = str(merged.get(key) or "").strip()
        if value and not value.startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail=f"{key} 必须使用 HTTP 或 HTTPS 地址")
        merged[key] = value
    if merged.get("enabled") and not all(merged.get(key) for key in ("client_id", "authorization_url", "token_url", "userinfo_url")):
        raise HTTPException(status_code=400, detail="启用单点登录前必须填写客户端 ID、授权地址、令牌地址和用户信息地址")
    if not str(payload.get("client_secret") or "").strip():
        merged["client_secret"] = current.get("client_secret") or ""
    storage.set_setting(_KEY, json.dumps(merged, ensure_ascii=False))
    return {"ok": True, "config": _public(merged)}


@router.post("/sso/login-url")
async def create_sso_login_url(payload: dict[str, Any]) -> dict[str, Any]:
    config = _load()
    if not config.get("enabled"):
        raise HTTPException(status_code=400, detail="单点登录未启用")
    redirect_uri = str(payload.get("redirect_uri") or config.get("redirect_uri") or "").strip()
    if not redirect_uri:
        raise HTTPException(status_code=400, detail="请配置单点登录回调地址")
    state = secrets.token_urlsafe(24)
    now = time.time()
    _STATES.update({key: value for key, value in _STATES.items() if now - value < 600})
    _STATES[state] = now
    query = urlencode({
        "client_id": config["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": config.get("scope") or "openid profile email",
        "state": state,
    })
    separator = "&" if "?" in config["authorization_url"] else "?"
    return {"ok": True, "url": f"{config['authorization_url']}{separator}{query}", "state": state}


@router.post("/sso/exchange")
async def exchange_sso_code(payload: dict[str, Any]) -> dict[str, Any]:
    config = _load()
    code = str(payload.get("code") or "").strip()
    state = str(payload.get("state") or "").strip()
    if not code or not state:
        raise HTTPException(status_code=400, detail="单点登录回调缺少 code 或 state")
    if _STATES.pop(state, 0) < time.time() - 600:
        raise HTTPException(status_code=400, detail="单点登录 state 已失效，请重新登录")
    redirect_uri = str(payload.get("redirect_uri") or config.get("redirect_uri") or "").strip()
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "client_id": config["client_id"],
    }
    if config.get("client_secret"):
        data["client_secret"] = config["client_secret"]
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            token_response = await client.post(config["token_url"], data=data, headers={"Accept": "application/json"})
            token_response.raise_for_status()
            token_data = token_response.json()
            access_token = token_data.get("access_token")
            if not access_token:
                raise ValueError("令牌响应缺少 access_token")
            userinfo_response = await client.get(
                config["userinfo_url"],
                headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
            )
            userinfo_response.raise_for_status()
            userinfo = userinfo_response.json()
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=400, detail=f"单点登录交换失败：{exc}") from exc
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    username = str(userinfo.get(config.get("username_claim") or "preferred_username") or userinfo.get("sub") or userinfo.get("email") or "sso-user")
    real_name = str(userinfo.get(config.get("real_name_claim") or "name") or username)
    return {"ok": True, "user": {"username": username, "realName": real_name, "desc": f"{config.get('provider') or 'SSO'} 用户"}}
