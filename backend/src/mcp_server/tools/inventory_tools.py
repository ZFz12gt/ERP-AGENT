"""
库存管理 MCP 工具
inventory_warning / inventory_page / inventory_check / inventory_inbound /
inventory_outbound / inventory_get

返回结构统一由 @erp_tool 产出：{ok, code, error_type, message, hint, data, meta, artifacts}。
"""

from fastmcp import FastMCP

from ..http_base import erp_client
from ..tool_result import check_page, ensure, erp_tool


def register_inventory_tools(mcp: FastMCP):
    """注册库存管理工具到 MCP Server"""

    @mcp.tool()
    @erp_tool
    async def inventory_warning():
        """获取库存预警列表，返回当前库存量低于安全库存的所有零部件。

        Returns:
            统一信封 JSON，成功时 data 为预警列表（每条含库存信息与零部件详情），
            meta.returned 为预警条数。空列表表示当前没有预警，不是错误。
        """
        return await erp_client.get("/api/inventory/warning")

    @mcp.tool()
    @erp_tool
    async def inventory_page(
        current: int = 1,
        size: int = 10,
        part_name: str = None,
        warehouse_location: str = None,
    ):
        """分页查询库存列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10，上限100
            part_name: 零件名称（可选，模糊匹配）
            warehouse_location: 仓库位置（可选）

        Returns:
            统一信封 JSON，成功时 data 为 {records, total, current, size, pages}，
            每条记录含 currentQuantity, safetyStock, warehouseLocation, partDetail。
        """
        current, size = check_page(current, size)
        params = {
            "current": current,
            "size": size,
            "partName": part_name,
            "warehouseLocation": warehouse_location,
        }
        return await erp_client.get("/api/inventory/page", params=params)

    @mcp.tool()
    @erp_tool
    async def inventory_check():
        """执行库存盘点，返回库存总览统计。

        Returns:
            统一信封 JSON，成功时 data 含总SKU数、预警数量、总库存价值等。
        """
        return await erp_client.get("/api/inventory/check")

    @mcp.tool()
    @erp_tool
    async def inventory_inbound(
        part_id: int,
        quantity: int,
        warehouse_location: str = None,
    ):
        """执行入库操作。

        Args:
            part_id: 零件ID（必填）
            quantity: 入库数量（必填，>0）
            warehouse_location: 仓库位置（可选）

        Returns:
            统一信封 JSON，成功时 data 为操作结果。库存不足/参数非法时 error_type=business。
        """
        ensure(
            isinstance(part_id, int) and part_id >= 1,
            f"part_id 必须是正整数，收到 {part_id!r}",
            "零件ID从 part_page 的结果里取",
        )
        ensure(
            isinstance(quantity, int) and quantity > 0,
            f"quantity 必须是正整数，收到 {quantity!r}",
            "数量必须大于 0，且必须是整数而不是字符串",
        )
        params = {
            "partId": part_id,
            "quantity": quantity,
            "warehouseLocation": warehouse_location,
        }
        return await erp_client.post("/api/inventory/inbound", params=params)

    @mcp.tool()
    @erp_tool
    async def inventory_outbound(part_id: int, quantity: int):
        """执行出库操作。

        Args:
            part_id: 零件ID（必填）
            quantity: 出库数量（必填，>0）

        Returns:
            统一信封 JSON，成功时 data 为操作结果。
            库存不足属于 error_type=business，先查 inventory_get 确认可用量再决定。
        """
        ensure(
            isinstance(part_id, int) and part_id >= 1,
            f"part_id 必须是正整数，收到 {part_id!r}",
            "零件ID从 part_page 的结果里取",
        )
        ensure(
            isinstance(quantity, int) and quantity > 0,
            f"quantity 必须是正整数，收到 {quantity!r}",
            "数量必须大于 0，且必须是整数而不是字符串",
        )
        params = {"partId": part_id, "quantity": quantity}
        return await erp_client.post("/api/inventory/outbound", params=params)

    @mcp.tool()
    @erp_tool
    async def inventory_get(id: int):
        """获取单条库存记录详情。

        Args:
            id: 库存记录ID

        Returns:
            统一信封 JSON，成功时 data 为库存详情。id 不存在时 error_type=business。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "库存记录ID从 inventory_page 的结果里取")
        return await erp_client.get(f"/api/inventory/get/{id}")
