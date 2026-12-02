"""
采购订单管理 MCP 工具
order_create / order_update / order_page / order_get / order_search_details /
order_statistics / order_update_status

返回结构统一由 @erp_tool 产出：{ok, code, error_type, message, hint, data, meta, artifacts}。
订单写入类接口收 JSON 字符串，解析失败属于参数错误（error_type=param），不会发到 ERP。
"""

import re

from fastmcp import FastMCP

from ..http_base import erp_client
from ..tool_result import check_enum, check_page, ensure, erp_tool, parse_json_arg

_STATUS = {0: "待审核", 1: "已审核", 2: "已发货", 3: "已收货", 4: "已完成"}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2})?$")


def _check_date(field: str, value: str | None) -> str | None:
    if value is None:
        return None
    ensure(
        isinstance(value, str) and _DATE.match(value),
        f"{field} 格式非法，收到 {value!r}",
        "日期格式 yyyy-MM-dd，时间可带 HH:mm:ss",
    )
    return value


def _check_order_payload(data: dict) -> dict:
    """下单/改单的最小结构校验：把后端 400 提前成 param，省一次往返。"""
    details = data.get("orderDetail")
    if details is not None:
        ensure(
            isinstance(details, list) and details,
            "orderDetail 必须是非空数组",
            "至少给一条明细：{\"partId\":1,\"quantity\":100,\"unitPrice\":25.5}",
        )
        for index, item in enumerate(details):
            ensure(
                isinstance(item, dict),
                f"orderDetail[{index}] 必须是对象",
                "明细格式：{\"partId\":1,\"quantity\":100,\"unitPrice\":25.5}",
            )
            ensure(
                isinstance(item.get("partId"), int) and item["partId"] >= 1,
                f"orderDetail[{index}].partId 必须是正整数，收到 {item.get('partId')!r}",
                "partId 用 part_page / part_search 查到的真实ID",
            )
            quantity = item.get("quantity")
            ensure(
                isinstance(quantity, int) and quantity >= 1,
                f"orderDetail[{index}].quantity 必须是 >=1 的整数，收到 {quantity!r}",
                "数量必须是整数，不能是字符串或小数",
            )
            price = item.get("unitPrice")
            ensure(
                isinstance(price, (int, float)) and price >= 0,
                f"orderDetail[{index}].unitPrice 必须 >=0，收到 {price!r}",
                "传数字类型的单价，例如 25.5",
            )
    return data


def register_order_tools(mcp: FastMCP):
    """注册采购订单管理工具到 MCP Server"""

    @mcp.tool()
    @erp_tool
    async def order_create(order_data: str):
        """创建采购订单。

        Args:
            order_data: 订单数据JSON字符串，格式：
                {
                    "orderNumber": "PO20260101001",  // 必填，订单编号
                    "totalAmount": 1000.0,           // 总金额
                    "status": 0,                     // 状态：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
                    "remark": "备注",
                    "orderDetail": [                 // 订单明细列表
                        {
                            "partId": 1,            // 必填，零部件ID
                            "quantity": 100,        // 必填，数量>=1
                            "unitPrice": 25.5,      // 必填，单价
                            "remark": "明细备注"
                        }
                    ]
                }

        Returns:
            统一信封 JSON，成功时 data 为创建后的完整订单（含 id）。
            orderNumber 重复时 error_type=business（code=409），换编号而不是重试。
        """
        data = _check_order_payload(parse_json_arg("order_data", order_data))
        return await erp_client.post("/api/orders/create", json_data=data)

    @mcp.tool()
    @erp_tool
    async def order_update(id: int, order_data: str):
        """更新采购订单。

        Args:
            id: 订单ID
            order_data: 更新的订单数据JSON字符串，格式同 order_create

        Returns:
            统一信封 JSON，成功时 data 为更新后的订单。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "订单ID从 order_page 的结果里取")
        data = _check_order_payload(parse_json_arg("order_data", order_data))
        return await erp_client.put(f"/api/orders/update/{id}", json_data=data)

    @mcp.tool()
    @erp_tool
    async def order_page(
        current: int = 1,
        size: int = 10,
        order_number: str = None,
        status: int = None,
        start_date: str = None,
        end_date: str = None,
    ):
        """分页查询采购订单列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10，上限100
            order_number: 订单编号（可选，模糊匹配）
            status: 订单状态（可选）：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            统一信封 JSON，成功时 data 为 {records, total, current, size, pages}，
            meta.total 是总条数——判断要不要翻页看它。
        """
        current, size = check_page(current, size)
        check_enum("status", status, _STATUS)
        _check_date("start_date", start_date)
        _check_date("end_date", end_date)
        params = {
            "current": current,
            "size": size,
            "orderNumber": order_number,
            "status": status,
            "startDate": start_date,
            "endDate": end_date,
        }
        return await erp_client.get("/api/orders/page", params=params)

    @mcp.tool()
    @erp_tool
    async def order_get(id: int):
        """获取单个采购订单的详细信息（含订单明细）。

        Args:
            id: 订单ID

        Returns:
            统一信封 JSON，成功时 data 含 orderNumber, totalAmount, status, orderTime,
            orderDetail[]。id 不存在时 error_type=business。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "订单ID从 order_page 的结果里取")
        return await erp_client.get(f"/api/orders/get/{id}")

    @mcp.tool()
    @erp_tool
    async def order_search_details(
        part_name: str = None,
        start_date: str = None,
        end_date: str = None,
    ):
        """搜索订单明细，支持按零部件名称和时间范围过滤。

        Args:
            part_name: 零部件名称（可选，模糊匹配）
            start_date: 开始时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss
            end_date: 结束时间（可选），支持 yyyy-MM-dd 或 yyyy-MM-dd HH:mm:ss

        Returns:
            统一信封 JSON，成功时 data 为订单明细列表（每条含零部件与供应商信息），
            meta.returned 为条数。注意该接口不分页，范围过大时收窄时间窗。
        """
        _check_date("start_date", start_date)
        _check_date("end_date", end_date)
        params = {
            "partName": part_name,
            "startDate": start_date,
            "endDate": end_date,
        }
        return await erp_client.get("/api/orders/search-details", params=params)

    @mcp.tool()
    @erp_tool
    async def order_statistics(
        start_date: str = None,
        end_date: str = None,
    ):
        """获取采购统计数据。

        Args:
            start_date: 开始日期（可选），格式 yyyy-MM-dd
            end_date: 结束日期（可选），格式 yyyy-MM-dd

        Returns:
            统一信封 JSON，成功时 data 含订单总数、总金额、各状态数量等。
        """
        _check_date("start_date", start_date)
        _check_date("end_date", end_date)
        params = {"startDate": start_date, "endDate": end_date}
        return await erp_client.get("/api/orders/statistics", params=params)

    @mcp.tool()
    @erp_tool
    async def order_update_status(id: int, status: int):
        """更新订单状态。

        Args:
            id: 订单ID
            status: 新状态：0=待审核,1=已审核,2=已发货,3=已收货,4=已完成

        Returns:
            统一信封 JSON，成功时 data 为操作结果。
            状态流转非法属于 error_type=business，先 order_get 看当前状态。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "订单ID从 order_page 的结果里取")
        check_enum("status", status, _STATUS)
        return await erp_client.patch(
            f"/api/orders/update-status/{id}", params={"status": status}
        )
