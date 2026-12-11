"""资产库接口（镜像 / 驱动 / 工具）。"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException

from ... import storage
from ...models import AssetIn, AssetOut

router = APIRouter()


@router.get("/assets", response_model=list[AssetOut])
async def list_assets(kind: Optional[str] = None) -> list[AssetOut]:
    return [AssetOut(**a) for a in storage.list_assets(kind)]


@router.post("/assets", response_model=AssetOut)
async def create_asset(payload: AssetIn) -> AssetOut:
    return AssetOut(**storage.add_asset(payload.kind, payload.name, payload.path, payload.meta))


@router.delete("/assets/{asset_id}")
async def delete_asset(asset_id: str) -> dict[str, bool]:
    if not storage.delete_asset(asset_id):
        raise HTTPException(status_code=404, detail="资产不存在")
    return {"deleted": True}
