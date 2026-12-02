"""跨班组调拨专用查询接口：库存归属核查与凭据轨迹。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services.transfer import TransferService

router = APIRouter(prefix="/api/transfer", tags=["跨班组调拨"])

service = TransferService()


@router.get("/spares/{spare_id}/availability")
def spare_availability(
    spare_id: int, team: str = Query(..., description="提出待办预留的班组")
) -> dict:
    """仓管核查该件当前实际留给谁、是否仍允许为该班组待办预留。"""
    result = service.spare_availability(spare_id, team.strip())
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result


@router.get("/vouchers/{entry_id}/trace")
def voucher_trace(entry_id: int) -> dict:
    """凭据轨迹：收回立即生效还是暂缓的理由、两班当时谁可实际发料。"""
    result = service.trace(entry_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result["message"])
    return result
