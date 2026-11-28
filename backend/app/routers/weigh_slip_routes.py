"""出架过秤联单与杀青按筐接收路由。

链路：料筐登记（绑定萎凋来源）→ 过秤联单批量提交（含补秤）→ 杀青持筐号投叶接收。
与通用资源路由分开注册，避免动态 /api/{module} 路径占用这些专用动作。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import (
    BasketRegisterPayload,
    FixingReceivePayload,
    WeighSlipPayload,
)
from app.services.fixing import FixingService
from app.services.weigh_slip import weigh_slip_service
from app.store import store

router = APIRouter(prefix="/api", tags=["出架过秤联单"])

fixing_service = FixingService()


# ── 料筐台账 ──

@router.get("/baskets")
def list_baskets(group_no: str | None = None) -> dict[str, Any]:
    """料筐台账：展示每个实际料筐的萎凋来源、过秤结论与接收状态。"""
    baskets = [
        weigh_slip_service._enrich_basket(basket)
        for basket in store.rows("baskets")
        if group_no is None or str(basket.get("筐组号", "")).strip() == group_no
    ]
    return {"ok": True, "items": baskets, "total": len(baskets)}


@router.post("/baskets/register")
def register_basket(payload: BasketRegisterPayload) -> dict[str, Any]:
    """登记料筐并确认萎凋来源。"""
    basket, error = store.register_basket(
        payload.basket_code, payload.group_no,
        payload.withering_id, payload.batch_no or "",
    )
    if basket is None:
        raise HTTPException(status_code=400, detail=error)
    return {"ok": True, "message": f"料筐 {payload.basket_code} 已登记并绑定萎凋来源",
            "entry": basket}


@router.get("/baskets/{basket_code}/evidence")
def basket_evidence(basket_code: str) -> dict[str, Any]:
    """回查料筐全部称重证据（含失败原值）与有效接收记录。"""
    evidence = weigh_slip_service.basket_evidence(basket_code)
    if evidence is None:
        raise HTTPException(status_code=404, detail=f"料筐 {basket_code} 不存在")
    return {"ok": True, "detail": evidence}


# ── 过秤联单 ──

@router.get("/weigh-slips")
def list_weigh_slips() -> dict[str, Any]:
    """联单列表：同一联单号的首次提交与补秤合并展示最新结论。"""
    items = weigh_slip_service.list_slips()
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/weigh-slips/{slip_no}")
def get_weigh_slip(slip_no: str) -> dict[str, Any]:
    """联单详情：含每次提交版本与每筐最新回执。"""
    slip = weigh_slip_service.get_slip(slip_no)
    if slip is None:
        raise HTTPException(status_code=404, detail=f"联单 {slip_no} 不存在")
    return {"ok": True, "entry": slip}


@router.post("/weigh-slips")
def submit_weigh_slip(payload: WeighSlipPayload) -> dict[str, Any]:
    """萎凋工位多选料筐，批量提交毛重/皮重/实称，形成出架过秤联单。"""
    slip, message = weigh_slip_service.submit_slip(payload.model_dump())
    if slip is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": slip}


@router.post("/weigh-slips/resubmit")
def resubmit_weigh_slip(payload: WeighSlipPayload) -> dict[str, Any]:
    """补秤：从首次联单继续；已投锅的筐不可再次录入，只回查原证据。"""
    slip, message = weigh_slip_service.resubmit_slip(payload.model_dump())
    if slip is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": slip}


@router.get("/weigh-waiting")
def weigh_waiting(group_no: str | None = None) -> dict[str, Any]:
    """杀青班等待队列：尚未入锅的料筐及其最新过秤结论。"""
    items = weigh_slip_service.waiting_baskets(group_no)
    return {"ok": True, "items": items, "total": len(items)}


# ── 杀青按筐接收 ──

@router.post("/fixing/receive")
def receive_fixing(payload: FixingReceivePayload) -> dict[str, Any]:
    """杀青师持料筐号码记录杀青：只接收合格过秤且未入锅的料筐。"""
    entry, message = fixing_service.receive_baskets(payload.model_dump())
    if entry is None:
        raise HTTPException(status_code=400, detail=message)
    return {"ok": True, "message": message, "entry": entry}


@router.get("/fixing/{entry_id}/baskets")
def fixing_baskets(entry_id: int) -> dict[str, Any]:
    """回查某笔杀青记录已经入锅的料筐。"""
    if store.find("fixing", entry_id) is None:
        raise HTTPException(status_code=404, detail=f"杀青记录 {entry_id} 不存在")
    items = fixing_service.list_received_baskets(entry_id)
    return {"ok": True, "items": items, "total": len(items)}
