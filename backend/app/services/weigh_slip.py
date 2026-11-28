"""出架过秤联单领域服务：萎凋出架 → 料筐过秤 → 杀青接收之间的称重证据链。

业务规则：
- 一份联单每条明细都对应一个实际料筐、确认的萎凋来源与一张秤回执；
- 料筐身份以筐号为准，相同秤号不表示两筐是同一个料筐；
- 秤回执皮重大于毛重判定为校验失败，该筐只能补秤，不能混进杀青投叶量；
- 补秤从首次联单继续：已受理且已投锅的筐只回查原证据，不允许再次录入；
- 失败原值永久保留可回查，未核实（未取得合格过秤）的料筐不能进锅。
"""
from __future__ import annotations

import time
from typing import Any

from app.store import store

# 联单总体状态
SLIP_ALL_PASSED = "全部合格"
SLIP_PARTIAL = "部分合格"
SLIP_ALL_FAILED = "全部不合格"

# 秤回执状态
RECEIPT_PASSED = "合格"
RECEIPT_FAILED = "不合格"

# 料筐过秤状态
BASKET_WAITING = "待过秤"
BASKET_PASSED = "已合格过秤"
BASKET_FAILED = "校验失败"
BASKET_ACCEPTED = "已接收"


class WeighSlipService:
    MODULE = "weigh_slips"

    # ── 联单提交（首次 / 补秤共用核心）──

    def submit_slip(self, payload: dict[str, Any], *, is_resubmit: bool = False
                    ) -> tuple[dict[str, Any] | None, str]:
        """多选料筐批量提交实称重量；补秤时 is_resubmit=True 且须带原联单号。"""
        request_id = str(payload.get("request_id") or "").strip()
        if request_id:
            cached = store.check_idempotent(request_id)
            if cached:
                return cached.get("slip"), f"幂等: {cached.get('message', '请求已处理')}"

        group_no = str(payload.get("group_no") or "").strip()
        items = payload.get("items") or []
        if not group_no:
            return None, "筐组号不能为空"
        if not items:
            return None, "至少选择一个料筐提交过秤"

        # 同一请求内不允许重复筐号（每行对应一个实际料筐）
        seen: set[str] = set()
        for line in items:
            code = str(line.get("basket_code") or "").strip()
            if not code:
                return None, "存在未填写筐号的明细行"
            if code in seen:
                return None, f"料筐 {code} 在同一联单中重复出现，一个料筐只能对应一条明细"
            seen.add(code)

        original_slip = None
        if is_resubmit:
            slip_no = str(payload.get("slip_no") or "").strip()
            if not slip_no:
                return None, "补秤必须携带首次联单编号"
            original_slip = self._find_latest_slip(slip_no)
            if original_slip is None:
                return None, f"联单 {slip_no} 不存在，补秤须从首次联单继续"
            original_baskets = {line["basket_code"] for line in original_slip["items"]}
            for line in items:
                code = str(line["basket_code"]).strip()
                if code not in original_baskets:
                    return None, f"料筐 {code} 不在联单 {slip_no} 范围内，补秤只能处理首次联单的料筐"

        # 逐条做料筐资格校验
        for line in items:
            code = str(line["basket_code"]).strip()
            basket = store.find_basket(code)
            if basket is None:
                return None, f"料筐 {code} 未登记，无法确认萎凋来源"
            if str(basket.get("筐组号", "")).strip() != group_no:
                return None, f"料筐 {code} 不属于筐组 {group_no}"
            reception = store.get_reception(code)
            if reception is not None:
                return None, (
                    f"料筐 {code} 已由杀青记录 {reception['fixing_entry_id']} 接收入锅，"
                    "只能回查原证据，不允许再次录入称重"
                )

        # 生成回执并逐行校验
        slip_rows = store.rows("weigh_slips")
        slip_id = max((int(r.get("id", 0)) for r in slip_rows), default=0) + 1
        slip_no = self._resolve_slip_no(payload, original_slip, slip_id)
        version = self._next_version(slip_no)
        now = time.time()

        persisted_lines: list[dict[str, Any]] = []
        passed = failed = 0
        for line in items:
            code = str(line["basket_code"]).strip()
            basket = store.find_basket(code)
            receipt, status, reason = self._build_receipt(code, line, slip_no, version)
            store.save_receipt(receipt)

            withering = store.find("withering", int(basket["withering_id"]))
            persisted_lines.append({
                "basket_code": code,
                "scale_no": str(line.get("scale_no") or "").strip(),
                "withering_id": int(basket["withering_id"]),
                "withering_no": (withering or {}).get("登记编号", ""),
                "batch_no": basket.get("批次号", ""),
                "gross_weight": receipt["gross_weight"],
                "tare_weight": receipt["tare_weight"],
                "actual_weight": receipt["actual_weight"],
                "net_weight": receipt["net_weight"],
                "receipt_id": receipt["id"],
                "receipt_status": status,
                "failure_reason": reason,
                "round": version,
            })
            if status == RECEIPT_PASSED:
                passed += 1
                store.mark_basket_receipt(code, receipt["id"], BASKET_PASSED)
            else:
                failed += 1
                store.mark_basket_receipt(code, receipt["id"], BASKET_FAILED)
            store.log_event("weigh_slips", slip_id, "weigh_receipt", {
                "slip_no": slip_no, "basket_code": code,
                "receipt_id": receipt["id"], "status": status,
            })

        if failed == 0:
            slip_status = SLIP_ALL_PASSED
        elif passed == 0:
            slip_status = SLIP_ALL_FAILED
        else:
            slip_status = SLIP_PARTIAL

        slip_row = {
            "id": slip_id,
            "slip_no": slip_no,
            "group_no": group_no,
            "operator": str(payload.get("operator") or "").strip(),
            "status": slip_status,
            "version": version,
            "submitted_at": now,
            "passed_count": passed,
            "failed_count": failed,
            "items": persisted_lines,
            "request_id": request_id,
        }
        slip_rows.append(slip_row)
        store.log_event("weigh_slips", slip_id,
                        "resubmit" if is_resubmit else "submit",
                        {"slip_no": slip_no, "version": version, "status": slip_status})

        result = self.get_slip(slip_no)
        message = self._build_message(slip_no, version, passed, failed, is_resubmit)
        if request_id:
            store.record_idempotent(request_id, {"slip": dict(slip_row), "message": message})
        return result, message

    def resubmit_slip(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """补秤：从首次联单继续，只允许提交原联单内尚未入锅的料筐。"""
        return self.submit_slip(payload, is_resubmit=True)

    # ── 查询 ──

    def list_slips(self) -> list[dict[str, Any]]:
        """联单列表：同一联单号的多次提交合并为一条，展示最新结论。"""
        latest: dict[str, dict[str, Any]] = {}
        for row in store.rows("weigh_slips"):
            latest[row["slip_no"]] = row
        return [self._enrich_slip(row) for row in latest.values()]

    def get_slip(self, slip_no: str) -> dict[str, Any] | None:
        latest = self._find_latest_slip(slip_no)
        if latest is None:
            return None
        return self._enrich_slip(latest)

    def waiting_baskets(self, group_no: str | None = None) -> list[dict[str, Any]]:
        """杀青班等待中的料筐：尚未投锅，含待过秤与校验失败待补秤。"""
        result = []
        for basket in store.rows("baskets"):
            if group_no and str(basket.get("筐组号", "")).strip() != group_no:
                continue
            if store.is_basket_accepted(basket["筐号"]):
                continue
            result.append(self._enrich_basket(basket))
        return result

    def basket_evidence(self, basket_code: str) -> dict[str, Any] | None:
        """料筐证据回查：全部历史秤回执（含失败原值）+ 有效接收记录。"""
        basket = store.find_basket(basket_code)
        if basket is None:
            return None
        receipts = store.list_receipts_for_basket(basket_code)
        receipts.sort(key=lambda r: int(r["id"]))
        reception = store.get_reception(basket_code)
        fixing_entry = None
        if reception:
            fixing_entry = store.find("fixing", reception["fixing_entry_id"])
        return {
            "basket": self._enrich_basket(basket),
            "receipts": receipts,
            "reception": reception,
            "fixing_entry": dict(fixing_entry) if fixing_entry else None,
        }

    # ── 内部工具 ──

    def _build_receipt(self, basket_code: str, line: dict[str, Any],
                       slip_no: str, version: int) -> tuple[dict[str, Any], str, str]:
        gross = self._to_float(line.get("gross_weight"))
        tare = self._to_float(line.get("tare_weight"))
        actual = self._to_float(line.get("actual_weight"))
        reason = ""
        if gross <= 0:
            reason = "毛重必须大于0"
        elif tare < 0:
            reason = "皮重不能为负数"
        elif tare >= gross:
            # 题设故障：秤回执显示皮重比毛重更大
            reason = f"皮重({tare}kg)大于等于毛重({gross}kg)，秤回执校验失败"
        elif actual <= 0:
            reason = "实称净重必须大于0"
        net = round(gross - tare, 3) if gross > 0 and tare >= 0 else 0.0
        receipt = {
            "id": store.next_receipt_id(),
            "slip_no": slip_no,
            "round": version,
            "basket_code": basket_code,
            "scale_no": str(line.get("scale_no") or "").strip(),
            "gross_weight": gross,
            "tare_weight": tare,
            "actual_weight": actual,
            "net_weight": net,
            "ts": time.time(),
        }
        status = RECEIPT_FAILED if reason else RECEIPT_PASSED
        receipt["status"] = status
        receipt["failure_reason"] = reason
        return receipt, status, reason

    def _enrich_slip(self, latest_row: dict[str, Any]) -> dict[str, Any]:
        """合并同联单号全部提交版本，给出每个料筐的最新结论与历史证据入口。"""
        slip_no = latest_row["slip_no"]
        versions = [r for r in store.rows("weigh_slips") if r["slip_no"] == slip_no]
        versions.sort(key=lambda r: int(r["version"]))

        # 每个料筐取最新一次回执
        latest_line: dict[str, dict[str, Any]] = {}
        for row in versions:
            for line in row["items"]:
                latest_line[line["basket_code"]] = line

        consolidated = []
        pass_total = fail_total = accepted_total = 0
        for code, line in latest_line.items():
            reception = store.get_reception(code)
            entry = dict(line)
            entry["accepted"] = reception is not None
            entry["accepted_fixing_id"] = reception["fixing_entry_id"] if reception else None
            entry["receipt_history_count"] = len(store.list_receipts_for_basket(code))
            consolidated.append(entry)
            if reception:
                accepted_total += 1
            elif line["receipt_status"] == RECEIPT_PASSED:
                pass_total += 1
            else:
                fail_total += 1
        consolidated.sort(key=lambda x: x["basket_code"])

        if fail_total == 0:
            overall = SLIP_ALL_PASSED
        elif pass_total + accepted_total == 0:
            overall = SLIP_ALL_FAILED
        else:
            overall = SLIP_PARTIAL

        return {
            "slip_no": slip_no,
            "group_no": latest_row["group_no"],
            "operator": latest_row.get("operator", ""),
            "status": overall,
            "latest_version": latest_row["version"],
            "submitted_at": latest_row["submitted_at"],
            "passed_count": pass_total,
            "failed_count": fail_total,
            "accepted_count": accepted_total,
            "versions": [
                {
                    "version": r["version"],
                    "status": r["status"],
                    "submitted_at": r["submitted_at"],
                    "passed_count": r["passed_count"],
                    "failed_count": r["failed_count"],
                    "items": r["items"],
                }
                for r in versions
            ],
            "items": consolidated,
        }

    def _enrich_basket(self, basket: dict[str, Any]) -> dict[str, Any]:
        data = dict(basket)
        withering = store.find("withering", int(basket["withering_id"]))
        data["withering_no"] = (withering or {}).get("登记编号", "")
        data["withering_status"] = (withering or {}).get("status", "")
        receipt_id = basket.get("current_receipt_id")
        data["latest_receipt"] = store.get_receipt(int(receipt_id)) if receipt_id else None
        reception = store.get_reception(basket["筐号"])
        data["reception"] = reception
        return data

    def _find_latest_slip(self, slip_no: str) -> dict[str, Any] | None:
        rows = [r for r in store.rows("weigh_slips") if r["slip_no"] == slip_no]
        if not rows:
            return None
        return max(rows, key=lambda r: int(r["version"]))

    def _next_version(self, slip_no: str) -> int:
        rows = [r for r in store.rows("weigh_slips") if r["slip_no"] == slip_no]
        return max((int(r["version"]) for r in rows), default=0) + 1

    def _resolve_slip_no(self, payload: dict[str, Any],
                         original_slip: dict[str, Any] | None, slip_id: int) -> str:
        if original_slip is not None:
            return original_slip["slip_no"]
        explicit = str(payload.get("slip_no") or "").strip()
        return explicit or f"WS-{int(time.time()) % 1000000:06d}-{slip_id}"

    def _build_message(self, slip_no: str, version: int, passed: int,
                       failed: int, is_resubmit: bool) -> str:
        prefix = f"补秤第{version}次提交" if is_resubmit else "过秤联单已受理"
        if failed == 0:
            return f"{prefix}：联单 {slip_no} 共 {passed} 筐全部过秤合格"
        if passed == 0:
            return f"{prefix}：联单 {slip_no} 共 {failed} 筐全部校验失败，须补秤后才能投锅"
        return (f"{prefix}：联单 {slip_no} {passed} 筐合格、{failed} 筐校验失败，"
                "失败料筐补秤前不得进入杀青投叶量")

    @staticmethod
    def _to_float(value: Any) -> float:
        try:
            return round(float(value), 3)
        except (TypeError, ValueError):
            return 0.0


weigh_slip_service = WeighSlipService()
