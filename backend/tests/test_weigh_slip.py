"""出架过秤联单与杀青按筐接收的端到端业务测试。

覆盖场景（对应用户需求）：
1. 多选料筐批量提交实称，两筐合格、一筐皮重>毛重校验失败；
2. 相同秤号不代表同一料筐，明细按筐号逐条独立；
3. 称重失败/未核实的料筐不能进锅，不能混进杀青投叶量；
4. 每个料筐只允许一笔有效接收，已入锅的筐重复投叶被拒绝；
5. 补秤从首次联单继续，已投锅的筐不能再次录入称重；
6. 补秤后失败原值仍可回查，未核实料筐仍不能进锅；
7. 合格料筐投叶量 = 合格回执净重合计，逐筐证据可回查；
8. 接口幂等：同一 request_id 重复提交不产生重复联单/接收。

直接调用领域服务与路由函数（仓库锁定依赖不含 httpx，无法起 TestClient）。
"""
from __future__ import annotations

import unittest

from fastapi import HTTPException

from app.routers import weigh_slip_routes as routes
from app.schemas import FixingReceivePayload, WeighSlipPayload
from app.store import store
from app.services.weigh_slip import (
    RECEIPT_FAILED,
    RECEIPT_PASSED,
    weigh_slip_service,
)


class WitheringWeighSlipFlowTest(unittest.TestCase):

    def setUp(self) -> None:
        # 全局 store 在测试方法间共享，每个方法用独立筐号/组号隔离，避免互相污染
        suffix = self.id().split(".")[-1].replace("test_", "")
        self.group = f"WG-{suffix}"
        self.slip_no = f"WS-{suffix}"
        withering = next(r for r in store.rows("withering") if r["status"] == "已确认")
        self.withering_id = int(withering["id"])
        self.batch_no = withering.get("批次号") or f"BATCH-{suffix}"
        withering["批次号"] = self.batch_no
        # 每方法独立三筐，筐号带方法后缀
        self.codes = [f"{base}-{suffix}" for base in ("T-A1", "T-A2", "T-A3")]
        for code in self.codes:
            basket, err = store.register_basket(
                code, self.group, self.withering_id, self.batch_no)
            self.assertIsNotNone(basket, err)
        self.code1, self.code2, self.code3 = self.codes

    def _slip_payload(self, *, slip_no: str | None = None,
                      request_id: str | None = None) -> WeighSlipPayload:
        return WeighSlipPayload(**{
            "group_no": self.group,
            "slip_no": slip_no or self.slip_no,
            "operator": "萎凋岗测试员",
            "request_id": request_id,
            "items": [
                # 前两筐共用同一台秤 SC-07，但它们是两个不同料筐
                {"basket_code": self.code1, "scale_no": "SC-07",
                 "gross_weight": 22.0, "tare_weight": 2.0, "actual_weight": 20.0},
                {"basket_code": self.code2, "scale_no": "SC-07",
                 "gross_weight": 24.0, "tare_weight": 2.2, "actual_weight": 21.8},
                # 第三筐秤回执皮重比毛重更大 -> 校验失败
                {"basket_code": self.code3, "scale_no": "SC-09",
                 "gross_weight": 18.0, "tare_weight": 19.5, "actual_weight": 0.0},
            ],
        })

    def _receive(self, codes: list[str], request_id: str | None = None):
        return routes.fixing_service.receive_baskets(FixingReceivePayload(
            basket_codes=codes, pot_temp=260.0, fixing_duration=8.0,
            loss_rate=10.0, operator="杀青师", request_id=request_id,
        ).model_dump())

    # ── 场景 1/2：批量提交、部分失败、同秤不同筐 ──

    def test_01_batch_submit_partial_failure(self):
        body = routes.submit_weigh_slip(self._slip_payload(request_id="req-slip-1"))
        self.assertTrue(body["ok"])
        entry = body["entry"]
        self.assertEqual(entry["status"], "部分合格")
        self.assertEqual(entry["passed_count"], 2)
        self.assertEqual(entry["failed_count"], 1)
        lines = {item["basket_code"]: item for item in entry["items"]}
        self.assertEqual(lines[self.code1]["receipt_status"], RECEIPT_PASSED)
        self.assertEqual(lines[self.code2]["receipt_status"], RECEIPT_PASSED)
        self.assertEqual(lines[self.code3]["receipt_status"], RECEIPT_FAILED)
        self.assertIn("皮重", lines[self.code3]["failure_reason"])
        # 相同秤号仍是两条独立明细、不同回执
        self.assertEqual(lines[self.code1]["scale_no"], lines[self.code2]["scale_no"])
        self.assertNotEqual(lines[self.code1]["receipt_id"],
                            lines[self.code2]["receipt_id"])
        # 料筐台账状态同步
        self.assertEqual(store.find_basket(self.code1)["weighing_status"], "已合格过秤")
        self.assertEqual(store.find_basket(self.code3)["weighing_status"], "校验失败")

    # ── 场景 8：联单幂等 ──

    def test_02_idempotent_submit(self):
        payload = self._slip_payload(request_id="req-slip-idem")
        routes.submit_weigh_slip(payload)
        slip, message = weigh_slip_service.submit_slip(payload.model_dump())
        self.assertIn("幂等", message)
        versions = [r for r in store.rows("weigh_slips")
                    if r["slip_no"] == self.slip_no
                    and r["request_id"] == "req-slip-idem"]
        self.assertEqual(len(versions), 1)

    # ── 场景 3：失败筐不能进锅，整笔拒绝且不占筐 ──

    def test_03_failed_basket_cannot_enter_fixing(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-BLOCK",
                                                    request_id="req-block"))
        with self.assertRaises(HTTPException) as ctx:
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=self.codes, pot_temp=260.0,
                fixing_duration=8.0, request_id="req-fix-block"))
        self.assertIn(self.code3, ctx.exception.detail)
        self.assertIn("不能进入杀青投叶量", ctx.exception.detail)
        for code in self.codes:
            self.assertFalse(store.is_basket_accepted(code))

    # ── 场景 7：合格筐投叶量=净重合计，逐筐可回查 ──

    def test_04_receive_only_passed_baskets(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-OK",
                                                    request_id="req-ok"))
        body = routes.receive_fixing(FixingReceivePayload(
            basket_codes=[self.code1, self.code2], pot_temp=260.0,
            fixing_duration=8.0, loss_rate=10.0,
            operator="杀青师", request_id="req-fix-ok"))
        entry = body["entry"]
        # 20.0 + 21.8 = 41.8kg
        self.assertEqual(float(entry["投叶量"]), 41.8)
        self.assertEqual(entry["status"], "已确认")
        self.assertEqual(len(entry["received_baskets"]), 2)
        self.assertTrue(store.is_basket_accepted(self.code1))
        self.assertTrue(store.is_basket_accepted(self.code2))
        # 产出重量按失重率回算：41.8 * 0.9
        self.assertAlmostEqual(float(entry["产出重量"]), 37.62, places=2)
        # 杀青记录可回查已入锅料筐
        back = routes.fixing_baskets(int(entry["id"]))
        self.assertEqual(back["total"], 2)

    # ── 场景 4：每筐仅一笔有效接收 ──

    def test_05_duplicate_reception_rejected(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-DUP",
                                                    request_id="req-dup"))
        entry, msg = self._receive([self.code1], request_id="req-dup-fix-1")
        self.assertIsNotNone(entry, msg)
        with self.assertRaises(HTTPException) as ctx:
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=[self.code1], pot_temp=260.0,
                fixing_duration=8.0, request_id="req-dup-fix-2"))
        self.assertIn("只允许一笔有效接收", ctx.exception.detail)

    # ── 场景 5：补秤从首次联单继续，已入锅筐禁止再录入 ──

    def test_06_resubmit_continues_from_first_slip(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-RE",
                                                    request_id="req-re-1"))
        entry, msg = self._receive([self.code1, self.code2],
                                   request_id="req-re-fix")
        self.assertIsNotNone(entry, msg)

        # 补秤带上已入锅的第一筐 -> 拒绝
        with self.assertRaises(HTTPException) as ctx:
            routes.resubmit_weigh_slip(WeighSlipPayload(
                group_no=self.group, slip_no="WS-RE", request_id="req-re-bad",
                items=[{"basket_code": self.code1, "scale_no": "SC-07",
                        "gross_weight": 22.0, "tare_weight": 2.0,
                        "actual_weight": 20.0}]))
        self.assertIn(self.code1, ctx.exception.detail)

        # 只对失败筐补秤：皮重修正为 1.8，净重 16.2
        body = routes.resubmit_weigh_slip(WeighSlipPayload(
            group_no=self.group, slip_no="WS-RE",
            operator="萎凋岗补秤", request_id="req-re-2",
            items=[{"basket_code": self.code3, "scale_no": "SC-09",
                    "gross_weight": 18.0, "tare_weight": 1.8,
                    "actual_weight": 16.2}]))
        slip = body["entry"]
        self.assertEqual(slip["latest_version"], 2)
        lines = {item["basket_code"]: item for item in slip["items"]}
        self.assertEqual(lines[self.code3]["receipt_status"], RECEIPT_PASSED)
        self.assertEqual(lines[self.code3]["net_weight"], 16.2)
        # 已入锅两筐在合并视图中标注为已接收
        self.assertTrue(lines[self.code1]["accepted"])
        self.assertTrue(lines[self.code2]["accepted"])

    # ── 场景 6：补秤后失败原值仍可回查 ──

    def test_07_failed_original_value_still_traceable(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-EV",
                                                    request_id="req-ev-1"))
        routes.resubmit_weigh_slip(WeighSlipPayload(
            group_no=self.group, slip_no="WS-EV", request_id="req-ev-2",
            items=[{"basket_code": self.code3, "scale_no": "SC-09",
                    "gross_weight": 18.0, "tare_weight": 1.8,
                    "actual_weight": 16.2}]))
        body = routes.basket_evidence(self.code3)
        receipts = body["detail"]["receipts"]
        self.assertEqual(len(receipts), 2)
        self.assertEqual(receipts[0]["status"], RECEIPT_FAILED)
        self.assertGreaterEqual(receipts[0]["tare_weight"],
                                receipts[0]["gross_weight"])
        self.assertEqual(receipts[1]["status"], RECEIPT_PASSED)

    # ── 场景 6：未核实料筐始终不能进锅 ──

    def test_08_unverified_basket_still_blocked(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-UN",
                                                    request_id="req-un"))
        with self.assertRaises(HTTPException) as ctx:
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=[self.code3], pot_temp=260.0,
                fixing_duration=8.0, request_id="req-un-fix"))
        self.assertIn("不能进入杀青投叶量", ctx.exception.detail)

        # 完全没过秤的新筐同样拦截
        fresh_code = f"T-A4-{self.id().split('.')[-1].replace('test_', '')}"
        fresh, err = store.register_basket(fresh_code, self.group,
                                           self.withering_id, self.batch_no)
        self.assertIsNotNone(fresh, err)
        with self.assertRaises(HTTPException):
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=[fresh_code], pot_temp=260.0,
                fixing_duration=8.0, request_id="req-un-fix-2"))

    # ── 一行一筐：同联单重复筐号拒绝 ──

    def test_09_duplicate_basket_code_rejected(self):
        payload = self._slip_payload(slip_no="WS-DUP2")
        data = payload.model_dump()
        data["items"].append(dict(data["items"][0]))
        with self.assertRaises(HTTPException) as ctx:
            routes.submit_weigh_slip(WeighSlipPayload(**data))
        self.assertIn("重复", ctx.exception.detail)

    # ── 场景 8：杀青接收幂等，不会二次占筐 ──

    def test_10_fixing_reception_idempotent(self):
        routes.submit_weigh_slip(self._slip_payload(slip_no="WS-IDEM",
                                                    request_id="req-idem-1"))
        body = FixingReceivePayload(
            basket_codes=[self.code2], pot_temp=270.0, fixing_duration=9.0,
            request_id="req-idem-fix").model_dump()
        e1, m1 = routes.fixing_service.receive_baskets(body)
        e2, m2 = routes.fixing_service.receive_baskets(body)
        self.assertIsNotNone(e1, m1)
        self.assertIn("幂等", m2)
        receptions = [r for r in store._fixing_receptions.values()
                      if r["basket_code"] == self.code2]
        self.assertEqual(len(receptions), 1)


class SeedBasketDemoTest(unittest.TestCase):
    """种子数据自带的 WG01 三筐可直接驱动完整演示链路。"""

    def test_seed_baskets_visible_in_waiting_queue(self):
        body = routes.weigh_waiting(group_no="WG01")
        codes = {item["筐号"] for item in body["items"]}
        self.assertEqual(codes, {"K-101", "K-102", "K-103"})

    def test_seed_demo_full_flow(self):
        """两筐合格、第三筐皮重异常 → 杀青先投第一筐 → 补秤 → 查看已入锅筐 → 继续投叶。"""
        body = routes.submit_weigh_slip(WeighSlipPayload(
            group_no="WG01", slip_no="WS-SEED-01", request_id="seed-1",
            items=[
                {"basket_code": "K-101", "scale_no": "SC-07",
                 "gross_weight": 25.0, "tare_weight": 2.5, "actual_weight": 22.5},
                {"basket_code": "K-102", "scale_no": "SC-07",
                 "gross_weight": 26.0, "tare_weight": 2.6, "actual_weight": 23.4},
                {"basket_code": "K-103", "scale_no": "SC-09",
                 "gross_weight": 20.0, "tare_weight": 21.0, "actual_weight": 0.0},
            ]))
        self.assertEqual(body["entry"]["status"], "部分合格")

        # 杀青师先持第一筐号码尝试记录杀青
        first = routes.receive_fixing(FixingReceivePayload(
            basket_codes=["K-101"], pot_temp=280.0, fixing_duration=10.0,
            loss_rate=5.0, request_id="seed-fix-1"))
        self.assertEqual(float(first["entry"]["投叶量"]), 22.5)

        # 第三筐未补秤前不能进锅
        with self.assertRaises(HTTPException):
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=["K-103"], pot_temp=280.0, fixing_duration=10.0))

        # 修正第三筐称重后办原联单补秤
        re = routes.resubmit_weigh_slip(WeighSlipPayload(
            group_no="WG01", slip_no="WS-SEED-01", request_id="seed-2",
            items=[{"basket_code": "K-103", "scale_no": "SC-09",
                    "gross_weight": 20.0, "tare_weight": 2.0,
                    "actual_weight": 18.0}]))
        self.assertEqual(re["entry"]["latest_version"], 2)

        # 看哪些筐此前已经入锅：K-101 再投被拒
        with self.assertRaises(HTTPException) as ctx:
            routes.receive_fixing(FixingReceivePayload(
                basket_codes=["K-101"], pot_temp=280.0, fixing_duration=10.0))
        self.assertIn("只允许一笔有效接收", ctx.exception.detail)

        # K-102、K-103 随后各自入锅
        for code, expected in (("K-102", 23.4), ("K-103", 18.0)):
            ok = routes.receive_fixing(FixingReceivePayload(
                basket_codes=[code], pot_temp=280.0, fixing_duration=10.0,
                request_id=f"seed-fix-{code}"))
            self.assertEqual(float(ok["entry"]["投叶量"]), expected)

        # 失败原值仍可回查
        evidence = routes.basket_evidence("K-103")
        statuses = [x["status"] for x in evidence["detail"]["receipts"]]
        self.assertEqual(statuses, ["不合格", "合格"])


if __name__ == "__main__":
    unittest.main()
