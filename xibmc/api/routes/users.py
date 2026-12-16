"""平台用户管理接口。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ... import user_manager

router = APIRouter(prefix="/users", tags=["users"])


class UserIn(BaseModel):
    username: str
    real_name: str = ""
    email: str = ""
    phone: str = ""
    role: str = "viewer"
    status: str = "enabled"
    password: str = ""


class PasswordIn(BaseModel):
    password: str


@router.get("")
def list_users() -> dict[str, Any]:
    return {"users": user_manager.list_users()}


@router.post("")
def create_user(payload: UserIn) -> dict[str, Any]:
    try:
        return {"ok": True, "user": user_manager.create_user(payload.model_dump())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{user_id}")
def update_user(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        return {"ok": True, "user": user_manager.update_user(user_id, payload)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{user_id}")
def delete_user(user_id: str) -> dict[str, Any]:
    if not user_manager.delete_user(user_id):
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"ok": True}


@router.put("/{user_id}/password")
def reset_password(user_id: str, payload: PasswordIn) -> dict[str, Any]:
    try:
        return {"ok": True, "user": user_manager.reset_password(user_id, payload.password)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{user_id}/reveal")
def reveal_password(user_id: str) -> dict[str, Any]:
    try:
        return {"ok": True, "password": user_manager.reveal_password(user_id)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
