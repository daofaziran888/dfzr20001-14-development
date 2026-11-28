"""内存数据仓库：支持批次血缘、事件日志、状态冻结与幂等校验。

真实项目里这里会换成数据库访问层；当前实现只依赖标准库，保证克隆下来就能起。
"""
from __future__ import annotations

import copy
import time
from typing import Any

from app.seed import SEED_ROWS


class Store:
    def __init__(self) -> None:
        self._tables: dict[str, list[dict[str, Any]]] = {
            name: [dict(row) for row in rows] for name, rows in SEED_ROWS.items()
        }
        # 批次号 -> 跨模块记录引用列表，每项 {"module": str, "entry_id": int}
        self._lineage: dict[str, list[dict[str, Any]]] = {}
        # 事件日志：每项 {"ts": float, "module": str, "entry_id": int, "action": str, "detail": dict}
        self._events: list[dict[str, Any]] = []
        # 幂等请求缓存：request_id -> 上次执行结果
        self._idempotency: dict[str, dict[str, Any]] = {}
        # 冻结标记：被不合格处置关联的记录 id -> True
        self._frozen: dict[tuple[str, int], str] = {}
        # 秤回执台账：回执id -> 回执（联单明细的称重证据，失败回执也永久保留可回查）
        self._weigh_receipts: dict[int, dict[str, Any]] = {}
        # 料筐有效接收台账：筐号 -> 接收记录（每个料筐最多一笔有效杀青接收）
        self._fixing_receptions: dict[str, dict[str, Any]] = {}
        # 初始化建种子血缘索引
        self._build_lineage_from_seed()

    # ── 表操作 ──

    def module_names(self) -> list[str]:
        return sorted(self._tables)

    def rows(self, module: str) -> list[dict[str, Any]]:
        return self._tables.setdefault(module, [])

    def find(self, module: str, entry_id: int) -> dict[str, Any] | None:
        for row in self.rows(module):
            if int(row.get("id", 0)) == entry_id:
                return row
        return None

    # ── 概览 ──

    def overview(self) -> dict[str, object]:
        modules: list[dict[str, object]] = []
        for name in self.module_names():
            rows = self.rows(name)
            modules.append({
                "name": name,
                "created": len(rows),
                "pending": sum(1 for row in rows if row.get("pending")),
                "abnormal": sum(1 for row in rows if row.get("abnormal")),
                "frozen": sum(1 for row in rows if row.get("frozen")),
            })
        cards = [
            {"label": "业务模块", "value": len(modules)},
            {"label": "今日新增", "value": sum(int(item["created"]) for item in modules)},
            {"label": "待处理", "value": sum(int(item["pending"]) for item in modules)},
            {"label": "异常量", "value": sum(int(item["abnormal"]) for item in modules)},
            {"label": "冻结数", "value": sum(int(item["frozen"]) for item in modules)},
        ]
        return {"cards": cards, "modules": modules}

    # ── 事件日志 ──

    def log_event(self, module: str, entry_id: int, action: str, detail: dict[str, Any] | None = None) -> None:
        self._events.append({
            "ts": time.time(),
            "module": module,
            "entry_id": entry_id,
            "action": action,
            "detail": detail or {},
        })

    def get_events(self, module: str | None = None, entry_id: int | None = None) -> list[dict[str, Any]]:
        result = self._events
        if module:
            result = [e for e in result if e["module"] == module]
        if entry_id is not None:
            result = [e for e in result if e["entry_id"] == entry_id]
        return result

    # ── 批次血缘 ──

    def register_lineage(self, batch_no: str, module: str, entry_id: int) -> None:
        if batch_no not in self._lineage:
            self._lineage[batch_no] = []
        # 避免重复注册
        if not any(e["module"] == module and e["entry_id"] == entry_id for e in self._lineage[batch_no]):
            self._lineage[batch_no].append({"module": module, "entry_id": entry_id})

    def get_lineage(self, batch_no: str) -> list[dict[str, Any]]:
        """返回批次的完整血缘链，包含每条记录的当前数据。"""
        entries = self._lineage.get(batch_no, [])
        result = []
        for entry in entries:
            row = self.find(entry["module"], entry["entry_id"])
            if row:
                result.append({
                    "module": entry["module"],
                    "entry_id": entry["entry_id"],
                    "data": dict(row),
                })
        return result

    def get_batch_lineage_nodes(self, batch_no: str) -> list[dict[str, Any]]:
        """返回批次血缘链中所有原始记录引用（不含当前数据副本）。"""
        return [dict(e) for e in self._lineage.get(batch_no, [])]

    # ── 幂等 ──

    def check_idempotent(self, request_id: str) -> dict[str, Any] | None:
        return self._idempotency.get(request_id)

    def record_idempotent(self, request_id: str, result: dict[str, Any]) -> None:
        self._idempotency[request_id] = dict(result)

    # ── 冻结 ──

    def freeze_entry(self, module: str, entry_id: int, reason: str) -> bool:
        row = self.find(module, entry_id)
        if row is None:
            return False
        row["frozen"] = True
        row["freeze_reason"] = reason
        self._frozen[(module, entry_id)] = reason
        return True

    def is_frozen(self, module: str, entry_id: int) -> bool:
        return self._frozen.get((module, entry_id)) is not None

    def get_frozen_reason(self, module: str, entry_id: int) -> str | None:
        return self._frozen.get((module, entry_id))

    # ── 重量/损耗计算辅助 ──

    def parse_weight(self, val: Any) -> float:
        """将业务字段值转为公斤数。"""
        try:
            return float(str(val).replace("kg", "").replace("斤", "").strip())
        except (ValueError, TypeError):
            return 0.0

    def record_weight_after_loss(self, row: dict[str, Any], input_weight_field: str,
                                  loss_field: str) -> float:
        """根据投入重量和损耗率计算产出重量并写入记录。"""
        input_weight = self.parse_weight(row.get(input_weight_field, 0))
        loss_rate = self.parse_weight(row.get(loss_field, 0)) / 100.0
        output_weight = round(input_weight * (1.0 - loss_rate), 3)
        row["产出重量"] = output_weight
        return output_weight

    # ── 料筐 / 过秤 / 杀青接收台账 ──

    def find_basket(self, basket_code: str) -> dict[str, Any] | None:
        """按筐号查料筐台账（筐号是料筐身份，秤号不是）。"""
        for row in self.rows("baskets"):
            if str(row.get("筐号", "")).strip() == str(basket_code).strip():
                return row
        return None

    def basket_by_id(self, basket_id: int) -> dict[str, Any] | None:
        for row in self.rows("baskets"):
            if int(row.get("id", 0)) == basket_id:
                return row
        return None

    def register_basket(self, basket_code: str, group_no: str,
                        withering_id: int, batch_no: str) -> tuple[dict[str, Any] | None, str]:
        """登记新料筐并绑定已确认萎凋来源；筐号不允许重复。"""
        if self.find_basket(basket_code) is not None:
            return None, f"料筐 {basket_code} 已登记，筐号不可重复"
        withering = self.find("withering", int(withering_id))
        if withering is None:
            return None, f"萎凋记录 {withering_id} 不存在，料筐无法确认来源"
        if withering.get("status") != "已确认":
            return None, f"萎凋记录 {withering_id} 未确认，料筐不能绑定该来源"
        rows = self.rows("baskets")
        basket = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "筐号": str(basket_code).strip(),
            "筐组号": str(group_no).strip(),
            "withering_id": int(withering_id),
            "批次号": batch_no or withering.get("批次号", ""),
            "weighing_status": "待过秤",
            "accepted_fixing_id": None,
            "current_receipt_id": None,
        }
        rows.append(basket)
        self.log_event("baskets", basket["id"], "register", {"筐号": basket["筐号"]})
        return basket, ""

    def next_receipt_id(self) -> int:
        return max(self._weigh_receipts.keys(), default=0) + 1

    def save_receipt(self, receipt: dict[str, Any]) -> dict[str, Any]:
        """留存秤回执；同一回执 id 覆盖写入（补秤时料筐产生新回执 id）。"""
        self._weigh_receipts[int(receipt["id"])] = receipt
        return receipt

    def get_receipt(self, receipt_id: int) -> dict[str, Any] | None:
        receipt = self._weigh_receipts.get(int(receipt_id))
        return dict(receipt) if receipt else None

    def list_receipts_for_basket(self, basket_code: str) -> list[dict[str, Any]]:
        """回查某料筐的全部秤回执（含校验失败的原始值），按回执 id 排序。"""
        return [
            dict(r) for r in self._weigh_receipts.values()
            if r.get("basket_code") == basket_code
        ]

    def mark_basket_receipt(self, basket_code: str, receipt_id: int | None,
                            status: str) -> None:
        """把料筐台账更新到最新过秤结论。"""
        basket = self.find_basket(basket_code)
        if basket is None:
            return
        basket["weighing_status"] = status
        basket["current_receipt_id"] = receipt_id

    def mark_basket_accepted(self, basket_code: str, fixing_entry_id: int) -> None:
        """料筐被某笔杀青记录接收后写入台账（每筐只允许一笔有效接收）。"""
        basket = self.find_basket(basket_code)
        if basket is not None:
            basket["accepted_fixing_id"] = int(fixing_entry_id)
            basket["weighing_status"] = "已接收"

    def get_reception(self, basket_code: str) -> dict[str, Any] | None:
        rec = self._fixing_receptions.get(str(basket_code).strip())
        return dict(rec) if rec else None

    def is_basket_accepted(self, basket_code: str) -> bool:
        return str(basket_code).strip() in self._fixing_receptions

    def record_reception(self, basket_code: str, fixing_entry_id: int,
                         slip_no: str, receipt_id: int, net_weight: float) -> None:
        """登记料筐的唯一有效杀青接收；重复登记直接拒绝。"""
        key = str(basket_code).strip()
        if key in self._fixing_receptions:
            raise ValueError(f"料筐 {basket_code} 已有有效接收，不允许重复入锅")
        self._fixing_receptions[key] = {
            "basket_code": key,
            "fixing_entry_id": int(fixing_entry_id),
            "slip_no": slip_no,
            "receipt_id": int(receipt_id),
            "net_weight": float(net_weight),
        }
        self.mark_basket_accepted(key, fixing_entry_id)

    # ── 种子血缘初始化 ──

    def _build_lineage_from_seed(self) -> None:
        """从种子数据中提取批次号并建立初始血缘索引。"""
        batch_modules = ["picking", "withering", "fixing", "rolling",
                         "fermentation", "drying", "grading", "blending",
                         "packing", "trace_code", "shipment"]
        for mod in batch_modules:
            for row in self.rows(mod):
                batch_no = row.get("批次号") or row.get("登记编号", "")
                if batch_no and "BATCH-" in str(batch_no):
                    self.register_lineage(batch_no, mod, int(row["id"]))


store = Store()