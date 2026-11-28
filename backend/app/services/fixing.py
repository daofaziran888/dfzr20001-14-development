"""杀青工序领域服务：记录杀青参数，校验锅温与投叶量范围，校验上游萎凋。

杀青班按实际料筐接收茶料：
- 只有在过秤联单中取得「合格」秤回执且尚未入锅的料筐才能投叶；
- 每个料筐只允许一笔有效接收，重复投叶直接拒绝；
- 称重失败、未核实的料筐不能混进确认的杀青投叶量。
"""
from __future__ import annotations
from typing import Any
from app.services.base import BaseModuleService
from app.services.weigh_slip import RECEIPT_PASSED, BASKET_ACCEPTED
from app.store import store

class FixingService(BaseModuleService):
    MODULE = "fixing"
    ENTITY = "杀青记录"
    OPERATION_TERM = "记录杀青"
    LIST_FIELDS = ["锅温设定", "杀青时长", "投叶量", "失重率", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["锅温设定", "杀青时长", "投叶量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"记录杀青": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def receive_baskets(self, payload: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """杀青师持料筐号码批量投叶入锅，逐筐门禁后形成一笔杀青记录。"""
        request_id = str(payload.get("request_id") or "").strip()
        if request_id:
            cached = store.check_idempotent(request_id)
            if cached:
                return cached.get("entry"), f"幂等: {cached.get('message', '请求已处理')}"

        basket_codes = [str(c).strip() for c in (payload.get("basket_codes") or []) if str(c).strip()]
        if not basket_codes:
            return None, "请至少选择一个料筐接收"

        # 逐筐门禁：身份、合格过秤、唯一接收、同一萎凋来源
        accepted_lines: list[dict[str, Any]] = []
        withering_ids: set[int] = set()
        batch_nos: set[str] = set()
        for code in basket_codes:
            basket = store.find_basket(code)
            if basket is None:
                return None, f"料筐 {code} 未登记，无法确认萎凋来源，不能投锅"
            if store.is_basket_accepted(code):
                reception = store.get_reception(code)
                return None, (
                    f"料筐 {code} 已有有效接收（杀青记录 {reception['fixing_entry_id']}），"
                    "每个料筐只允许一笔有效接收，可回查原证据"
                )
            receipt_id = basket.get("current_receipt_id")
            receipt = store.get_receipt(int(receipt_id)) if receipt_id else None
            if receipt is None or receipt.get("status") != RECEIPT_PASSED:
                reason = (receipt or {}).get("failure_reason", "尚无合格过秤回执")
                return None, f"料筐 {code} 未核实过秤（{reason}），不能进入杀青投叶量"
            withering = store.find("withering", int(basket["withering_id"]))
            if withering is None or withering.get("status") != "已确认":
                return None, f"料筐 {code} 的萎凋来源 {basket['withering_id']} 未确认，不能投锅"
            withering_ids.add(int(basket["withering_id"]))
            if basket.get("批次号"):
                batch_nos.add(str(basket["批次号"]))
            accepted_lines.append({
                "basket_code": code,
                "receipt_id": int(receipt_id),
                "net_weight": float(receipt["net_weight"]),
                "withering_id": int(basket["withering_id"]),
            })

        if len(withering_ids) > 1:
            return None, "同一笔杀青记录只能接收同一萎凋来源的料筐，请分批投锅"

        total_weight = round(sum(line["net_weight"] for line in accepted_lines), 3)
        if total_weight <= 0:
            return None, "合格料筐净重合计为0，无法形成投叶量"

        loss_rate = float(payload.get("loss_rate") or 0.0)
        values = {
            "锅温设定": payload.get("pot_temp"),
            "杀青时长": payload.get("fixing_duration"),
            "投叶量": total_weight,
            "失重率": loss_rate,
            "负责人": payload.get("operator") or "",
            "备注说明": f"按料筐接收：{'、'.join(basket_codes)}",
            "上游工序": "withering",
            "上游记录ID": accepted_lines[0]["withering_id"],
            "批次号": next(iter(batch_nos)) if batch_nos else "",
            "上游重量": total_weight,
            "basket_codes": ",".join(basket_codes),
        }
        entry, errors = self.create_entry(values)
        if entry is None:
            return None, "杀青接收被业务规则拒绝：" + "、".join(errors)

        # 逐筐登记唯一有效接收（create_entry 成功后才写台账，保证不占筐）
        slip_no = store.get_receipt(accepted_lines[0]["receipt_id"])["slip_no"]
        for line in accepted_lines:
            store.record_reception(
                line["basket_code"], int(entry["id"]), slip_no,
                line["receipt_id"], line["net_weight"],
            )
            store.log_event("fixing", int(entry["id"]), "receive_basket", {
                "basket_code": line["basket_code"],
                "receipt_id": line["receipt_id"],
                "net_weight": line["net_weight"],
            })

        entry["received_baskets"] = [
            {
                "basket_code": line["basket_code"],
                "receipt_id": line["receipt_id"],
                "net_weight": line["net_weight"],
            }
            for line in accepted_lines
        ]
        entry["status"] = "已确认"
        entry["pending"] = False
        loss_rate_dec = loss_rate / 100.0
        entry["产出重量"] = round(total_weight * (1.0 - loss_rate_dec), 3)
        batch_no = entry.get("批次号")
        if batch_no:
            store.register_lineage(batch_no, "fixing", int(entry["id"]))
        store.log_event("fixing", int(entry["id"]), "记录杀青",
                        {"basket_codes": basket_codes, "投叶量": total_weight})

        message = (f"已接收 {len(accepted_lines)} 个料筐入锅，"
                   f"确认投叶量 {total_weight}kg（杀青记录 {entry['id']}）")
        if request_id:
            store.record_idempotent(request_id, {"entry": dict(entry), "message": message})
        return entry, message

    def list_received_baskets(self, entry_id: int) -> list[dict[str, Any]]:
        """回查某笔杀青记录已经入锅的料筐及其称重证据。"""
        result = []
        for code, reception in store._fixing_receptions.items():
            if int(reception["fixing_entry_id"]) == int(entry_id):
                result.append({
                    "basket_code": code,
                    "slip_no": reception["slip_no"],
                    "receipt_id": reception["receipt_id"],
                    "net_weight": reception["net_weight"],
                    "receipt": store.get_reception(reception["receipt_id"]),
                })
        result.sort(key=lambda item: item["basket_code"])
        return result

    def validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors = []
        temp = store.parse_weight(values.get("锅温设定", "0"))
        if temp < 180:
            errors.append("锅温设定不得低于180℃")
        elif temp > 350:
            errors.append("锅温设定不得高于350℃")
        leaf_weight = store.parse_weight(values.get("投叶量", "0"))
        if leaf_weight <= 0:
            errors.append("投叶量必须大于0")
        weight_loss = store.parse_weight(values.get("失重率", "0"))
        if weight_loss < 0 or weight_loss > 50:
            errors.append("杀青失重率应在0-50%之间")
        # 上游工序校验
        upstream_module = values.get("上游工序")
        upstream_id = values.get("上游记录ID")
        if upstream_module and upstream_id is not None:
            upstream = store.find(upstream_module, int(upstream_id))
            if upstream is None:
                errors.append(f"上游记录 {upstream_module}/{upstream_id} 不存在")
            elif upstream.get("status") != "已确认":
                errors.append(f"上游记录 {upstream_module}/{upstream_id} 未确认，不能进行杀青")
        return errors

    def on_confirm(self, entry: dict[str, Any], action: str) -> tuple[bool, str | None]:
        """杀青确认后计算重量和产出。"""
        if action == "记录杀青":
            upstream_weight = store.parse_weight(entry.get("上游重量", "0"))
            loss_rate = store.parse_weight(entry.get("失重率", "0")) / 100.0
            if upstream_weight > 0 and loss_rate > 0:
                entry["产出重量"] = round(upstream_weight * (1.0 - loss_rate), 3)
        return True, None

    def calc_weight_after_fixing(self, input_weight: float, loss_rate: float) -> float:
        """根据投入重量和失重率计算杀青后重量。"""
        return round(input_weight * (1.0 - loss_rate / 100.0), 3)

    def get_upstream_withering(self, entry_id: int) -> dict[str, Any] | None:
        """获取杀青记录的上游萎凋记录。"""
        row = store.find(self.MODULE, entry_id)
        if row is None:
            return None
        upstream_module = row.get("上游工序")
        upstream_id = row.get("上游记录ID")
        if upstream_module and upstream_id is not None:
            return store.find(upstream_module, int(upstream_id))
        return None