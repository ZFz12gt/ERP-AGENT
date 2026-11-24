"""校验 request_order_info 的前置门：只读任务不能触发"补充订单信息"中断。

回归背景：v4.1 模型在"查零件是否存在""多零件合计金额"这类只读任务上也会调用
request_order_info，把只读任务包装成"订单缺字段"，导致会话悬在中断状态。
"""
import json
import unittest

from src.agent.tools.hitl_tools import order_interrupt_allowed, request_order_info


class OrderInterruptGateTests(unittest.TestCase):
    # 真实失败样本 1：查一个不存在的零件，却被包装成订单缺字段
    def test_readonly_lookup_is_rejected(self):
        data = {"intentType": "part_existence_query", "partId": 90001,
                "partIdValid": False, "orderNumber": None, "orderDetail": None}
        missing = ["orderNumber", "partId (有效零部件ID)", "orderDetail", "quantity", "unitPrice"]
        allowed, reason = order_interrupt_allowed(data, missing)
        self.assertFalse(allowed)
        self.assertIn("建单意图", reason)

    # 真实失败样本 2：只算合计，模型自己都写了"不下单"
    def test_calculation_only_is_rejected(self):
        data = {"orderDetail": [{"partId": 102, "quantity": 3, "unitPrice": 20}],
                "totalAmount": 180,
                "intent": "仅计算合计，用户明确不下单、不生成图表"}
        allowed, reason = order_interrupt_allowed(data, ["orderNumber"])
        self.assertFalse(allowed)
        self.assertIn("只读", reason)

    # 正常路径：用户确实在建单，只缺数量
    def test_real_order_missing_quantity_is_allowed(self):
        data = {"orderNumber": "EVAL-MISSING-0", "partId": 101, "unitPrice": 17}
        allowed, _ = order_interrupt_allowed(data, ["quantity"])
        self.assertTrue(allowed)

    # 用户口头说下单但模型还没填订单号：靠意图放行
    def test_explicit_order_intent_without_number_is_allowed(self):
        data = {"intent": "用户要求创建采购订单", "partId": 73}
        allowed, _ = order_interrupt_allowed(data, ["orderNumber", "quantity"])
        self.assertTrue(allowed)

    # 非订单字段混进 missing：即使有订单号也不许弹卡片
    def test_non_order_missing_field_is_rejected(self):
        data = {"orderNumber": "X-1"}
        allowed, reason = order_interrupt_allowed(data, ["orderNumber", "intentType"])
        self.assertFalse(allowed)
        self.assertIn("非订单字段", reason)

    # 工具层：被拒时不产生中断，而是回一个可读的跳过说明
    def test_tool_returns_skip_notice(self):
        out = request_order_info.invoke({
            "extracted_data": json.dumps({"intentType": "part_existence_query", "partId": 90001}),
            "missing_fields": json.dumps(["orderNumber", "orderDetail"]),
        })
        payload = json.loads(out)
        self.assertTrue(payload["interrupt_skipped"])
        self.assertIn("不应向用户索要订单字段", payload["guidance"])


if __name__ == "__main__":
    unittest.main()
