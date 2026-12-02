"""MCP 工具信封契约测试：结构、异常分层、输出预算。

设计原则（对齐 test_harness_contract）：
- 不依赖 LLM / 网络 / MongoDB，用假的 erp_client 驱动，秒级运行；
- 只测契约：23 个工具都必须产出同一个信封，错误必须分层，超大结果必须可解析。
"""

from __future__ import annotations

import asyncio
import importlib
import json
import unittest
from unittest.mock import patch

from src.mcp_server import tool_result as tr

ENVELOPE_KEYS = {"ok", "code", "data", "meta", "hint", "message", "error_type", "artifacts"}
REGISTRARS = [
    ("suppliers_tools", "register_supplier_tools"),
    ("parts_tools", "register_parts_tools"),
    ("inventory_tools", "register_inventory_tools"),
    ("order_tools", "register_order_tools"),
]


class FakeClient:
    """模拟 http_base 的返回：成功 {code:200,...}，失败 {code:xxx,...}。"""

    def __init__(self, data=None, code=200, message="success"):
        self.data, self.code, self.message = data, code, message
        self.calls: list[tuple[str, str]] = []

    def _answer(self):
        return {"code": self.code, "message": self.message, "data": self.data}

    async def get(self, path, params=None, **kwargs):
        self.calls.append(("GET", path))
        return self._answer()

    async def post(self, path, json_data=None, params=None, **kwargs):
        self.calls.append(("POST", path))
        return self._answer()

    async def put(self, path, json_data=None, params=None, **kwargs):
        self.calls.append(("PUT", path))
        return self._answer()

    async def patch(self, path, params=None, **kwargs):
        self.calls.append(("PATCH", path))
        return self._answer()


class Registry:
    """最简注册器：保留原函数名，便于直接 await 调用。"""

    def __init__(self):
        self.tools: dict[str, object] = {}

    def tool(self):
        def register(fn):
            self.tools[fn.__name__] = fn
            return fn
        return register


def build(client):
    """注册全部工具并把 erp_client 换成假实现。"""
    registry = Registry()
    patches = []
    for module_name, registrar in REGISTRARS:
        module = importlib.import_module(f"src.mcp_server.tools.{module_name}")
        patches.append(patch.object(module, "erp_client", client))
        getattr(module, registrar)(registry)
    for p in patches:
        p.start()
    return registry, patches


class EnvelopeContractTest(unittest.TestCase):
    def setUp(self):
        self._patches = []

    def tearDown(self):
        for p in self._patches:
            p.stop()

    def _run(self, client, name, **kwargs):
        registry, patches = build(client)
        self._patches.extend(patches)
        raw = asyncio.run(registry.tools[name](**kwargs))
        self.assertIsInstance(raw, str, "工具必须返回 JSON 字符串")
        return json.loads(raw), raw, registry

    # ---------------- 结构 ----------------
    def test_all_23_tools_return_same_envelope(self):
        calls = {
            "supplier_query": {"name": "博世"},
            "supplier_page": {},
            "supplier_get": {"id": 1},
            "supplier_create": {"supplier_code": "SUP-1", "name": "博世"},
            "supplier_update_status": {"id": 1, "status": 0},
            "part_query": {"id": 1},
            "part_search": {"name": "火花塞"},
            "part_by_supplier": {"supplier_id": 1},
            "part_page": {},
            "part_create": {"part_code": "PT-1", "name": "火花塞", "purchase_price": 25.5},
            "order_create": {"order_data": '{"orderNumber":"PO1","orderDetail":[{"partId":1,"quantity":2,"unitPrice":3.5}]}'},
            "order_update": {"id": 1, "order_data": '{"orderNumber":"PO1"}'},
            "order_page": {},
            "order_get": {"id": 1},
            "order_search_details": {},
            "order_statistics": {},
            "order_update_status": {"id": 1, "status": 2},
            "inventory_warning": {},
            "inventory_page": {},
            "inventory_check": {},
            "inventory_inbound": {"part_id": 1, "quantity": 5},
            "inventory_outbound": {"part_id": 1, "quantity": 5},
            "inventory_get": {"id": 1},
        }
        registry, patches = build(FakeClient(data={"id": 1, "name": "x"}))
        self._patches.extend(patches)
        self.assertEqual(len(registry.tools), 23, "工具数量变了，同步更新本测试")
        self.assertEqual(set(registry.tools), set(calls), "有工具没有纳入契约测试")

        for name, kwargs in calls.items():
            with self.subTest(tool=name):
                envelope = json.loads(asyncio.run(registry.tools[name](**kwargs)))
                self.assertLessEqual(set(envelope), ENVELOPE_KEYS, "出现了未约定的字段")
                self.assertTrue(envelope["ok"], envelope)
                self.assertEqual(envelope["code"], 0)
                self.assertNotIn("success", envelope, "ok 与 success 重复，只保留 ok")
                self.assertNotIn("duration_ms", envelope, "耗时只进日志，不进上下文")

    # ---------------- 参数层：不发请求 ----------------
    def test_param_error_never_reaches_erp(self):
        client = FakeClient(data=[])
        envelope, _, _ = self._run(client, "order_create", order_data="{不是JSON")
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["error_type"], "param")
        self.assertEqual(envelope["code"], 400)
        self.assertTrue(envelope["hint"])
        self.assertEqual(client.calls, [], "参数错误不应该打到 ERP")

    def test_page_size_and_enum_guarded(self):
        client = FakeClient(data=[])
        envelope, _, _ = self._run(client, "order_page", size=10_000)
        self.assertEqual(envelope["error_type"], "param")
        self.assertIn("100", envelope["message"] + envelope["hint"])

        envelope, _, _ = self._run(client, "supplier_update_status", id=1, status=9)
        self.assertEqual(envelope["error_type"], "param")
        self.assertIn("0=", envelope["hint"])
        self.assertEqual(client.calls, [])

    def test_order_detail_validated_before_send(self):
        client = FakeClient(data={})
        bad = '{"orderNumber":"PO1","orderDetail":[{"partId":1,"quantity":0,"unitPrice":1}]}'
        envelope, _, _ = self._run(client, "order_create", order_data=bad)
        self.assertEqual(envelope["error_type"], "param")
        self.assertIn("quantity", envelope["message"])
        self.assertEqual(client.calls, [])

    # ---------------- 业务层 / 系统层 ----------------
    def test_business_error_passes_through_backend_message(self):
        # http_base 对非 200 的兜底：真实原因藏在 data 里
        client = FakeClient(
            code=409,
            message="HTTP Error: 409",
            data={"code": 409, "message": "订单号已存在", "data": None},
        )
        envelope, _, _ = self._run(client, "order_create",
                                   order_data='{"orderNumber":"PO1"}')
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["error_type"], "business")
        self.assertIn("订单号已存在", envelope["message"], "必须挖出后端真实 message")
        self.assertNotIn("data", envelope, "失败时不回显请求体")

    def test_system_error_is_retryable_and_hides_traceback(self):
        client = FakeClient(code=503, message="HTTP Error: 503", data=None)
        envelope, _, _ = self._run(client, "inventory_warning")
        self.assertEqual(envelope["error_type"], "system")
        self.assertIn("重试", envelope["hint"])

    def test_unexpected_exception_is_classified_not_raised(self):
        class Boom(FakeClient):
            async def get(self, path, params=None, **kwargs):
                raise RuntimeError("connection reset by peer")

        envelope, raw, _ = self._run(Boom(), "part_query", id=1)
        self.assertFalse(envelope["ok"])
        self.assertEqual(envelope["error_type"], "system")
        self.assertEqual(envelope["code"], 500)
        self.assertNotIn("Traceback", raw)

    # ---------------- 输出预算 ----------------
    def test_large_pagination_is_compressed_not_sliced(self):
        rows = [{"id": i, "name": f"零部件{i}", "description": "说明" * 40} for i in range(2000)]
        data = {"records": rows, "total": 2000, "current": 1, "size": 2000, "pages": 1}
        envelope, raw, _ = self._run(FakeClient(data=data), "inventory_page", size=100)
        self.assertLessEqual(tr.estimate_tokens(raw), tr.MCP_RESULT_MAX_TOKENS)
        self.assertLessEqual(len(raw), tr.MCP_RESULT_MAX_CHARS)
        self.assertTrue(envelope["meta"]["truncated"])
        self.assertEqual(envelope["meta"]["total"], 2000, "必须保留总数，否则模型不知道还有多少")
        self.assertLess(envelope["meta"]["returned"], 2000)
        self.assertIn("翻页", envelope["hint"])

    def test_truncated_output_stays_valid_json(self):
        rows = [{"id": i, "blob": "长文本" * 5000} for i in range(3)]
        envelope, raw, _ = self._run(FakeClient(data={"records": rows, "total": 3}), "part_page")
        self.assertIsInstance(envelope, dict)  # json.loads 成功即合法
        self.assertTrue(envelope["meta"]["truncated"])
        self.assertLessEqual(len(raw), tr.MCP_RESULT_MAX_CHARS)

    def test_empty_result_is_marked_not_guessed(self):
        envelope, raw, _ = self._run(FakeClient(data=[]), "inventory_warning")
        self.assertTrue(envelope["ok"])
        self.assertEqual(envelope["meta"], {"returned": 0})
        self.assertNotIn("truncated", envelope["meta"])


class TokenEstimatorTest(unittest.TestCase):
    def test_chinese_costs_more_than_ascii(self):
        self.assertGreater(tr.estimate_tokens("零" * 100), tr.estimate_tokens("a" * 100))

    def test_serialize_drops_empty_fields(self):
        text = tr.serialize(tr.ToolResult(ok=True, data=[]))
        self.assertNotIn("hint", text)
        self.assertNotIn("artifacts", text)
        self.assertNotIn("error_type", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
