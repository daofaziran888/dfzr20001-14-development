"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class BasketRegisterPayload(BaseModel):
    """料筐登记：绑定实际料筐与萎凋来源。"""
    basket_code: str
    group_no: str
    withering_id: int
    batch_no: str | None = None


class WeighLineInput(BaseModel):
    """联单明细：一行对应一个实际料筐 + 一张秤回执（毛重/皮重/实称）。"""
    basket_code: str
    scale_no: str
    gross_weight: float  # 毛重（含筐）
    tare_weight: float   # 皮重（空筐）
    actual_weight: float  # 实称净重（过秤员现场确认值，需与毛重-皮重核对）


class WeighSlipPayload(BaseModel):
    """出架过秤联单：多选料筐批量提交实称重量。"""
    group_no: str
    slip_no: str | None = None
    operator: str | None = None
    request_id: str | None = None
    items: list[WeighLineInput] = Field(default_factory=list)


class FixingReceivePayload(BaseModel):
    """杀青按筐接收：只允许拿着已合格过秤的料筐投叶入锅。"""
    basket_codes: list[str] = Field(default_factory=list)
    pot_temp: float
    fixing_duration: float
    loss_rate: float | None = 0.0
    operator: str | None = None
    request_id: str | None = None
