"""
产品/零部件管理 MCP 工具
part_query / part_search / part_by_supplier / part_page / part_create

返回结构统一由 @erp_tool 产出：{ok, code, error_type, message, hint, data, meta, artifacts}。
"""

from fastmcp import FastMCP

from ..http_base import erp_client
from ..tool_result import check_page, ensure, erp_tool, require_text


def register_parts_tools(mcp: FastMCP):
    """注册零部件管理工具到 MCP Server"""

    @mcp.tool()
    @erp_tool
    async def part_query(id: int):
        """获取单个零部件的详细信息。

        Args:
            id: 零部件ID

        Returns:
            统一信封 JSON，成功时 data 含 partCode, name, model, specification, unit,
            purchasePrice, suggestedRetailPrice, stockWarningValue, supplierId, category, description。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "零部件ID从 part_page 的结果里取")
        return await erp_client.get(f"/api/parts/get/{id}")

    @mcp.tool()
    @erp_tool
    async def part_search(name: str):
        """根据名称关键字搜索零部件。

        Args:
            name: 零件名称关键字，例如"火花塞"、"刹车片"、"滤芯"

        Returns:
            统一信封 JSON，成功时 data 为匹配的零部件列表，meta.returned 为条数。
            列表接口不分页，结果过多时改用 part_page 精确过滤。
        """
        keyword = require_text("name", name, '传零件名称关键字，例如"火花塞"、"刹车片"')
        return await erp_client.get("/api/parts/search", params={"name": keyword})

    @mcp.tool()
    @erp_tool
    async def part_by_supplier(supplier_id: int):
        """获取指定供应商的所有产品列表。

        Args:
            supplier_id: 供应商ID

        Returns:
            统一信封 JSON，成功时 data 为该供应商提供的零部件列表。
        """
        ensure(
            isinstance(supplier_id, int) and supplier_id >= 1,
            f"supplier_id 必须是正整数，收到 {supplier_id!r}",
            "供应商ID从 supplier_page 的结果里取",
        )
        return await erp_client.get(f"/api/parts/supplier/{supplier_id}")

    @mcp.tool()
    @erp_tool
    async def part_page(
        current: int = 1,
        size: int = 10,
        name: str = None,
        category: str = None,
        supplier_id: int = None,
    ):
        """分页查询零部件列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10，上限100
            name: 零件名称（可选，模糊匹配）
            category: 分类（可选），例如"发动机系统"、"制动系统"、"电气系统"
            supplier_id: 供应商ID（可选）

        Returns:
            统一信封 JSON，成功时 data 为 {records, total, current, size, pages}，
            meta.total 是总条数——判断要不要翻页看它。
        """
        current, size = check_page(current, size)
        params = {
            "current": current,
            "size": size,
            "name": name,
            "category": category,
            "supplierId": supplier_id,
        }
        return await erp_client.get("/api/parts/page", params=params)

    @mcp.tool()
    @erp_tool
    async def part_create(
        part_code: str,
        name: str,
        purchase_price: float,
        model: str = None,
        specification: str = None,
        unit: str = None,
        suggested_retail_price: float = None,
        stock_warning_value: int = None,
        supplier_id: int = None,
        category: str = None,
        description: str = None,
    ):
        """创建新零部件。

        Args:
            part_code: 零件编码（必填）
            name: 零件名称（必填）
            purchase_price: 采购单价（必填，>=0）
            model: 型号
            specification: 规格
            unit: 单位（个/套/件）
            suggested_retail_price: 建议零售价
            stock_warning_value: 库存预警值
            supplier_id: 供应商ID
            category: 分类
            description: 描述

        Returns:
            统一信封 JSON，成功时 data 为创建后的完整零部件对象。
            编码重复时 error_type=business（code=409），换编码而不是重试。
        """
        code_text = require_text("part_code", part_code, "零件编码必须唯一，例如 PT-001")
        name_text = require_text("name", name)
        ensure(
            isinstance(purchase_price, (int, float)) and purchase_price >= 0,
            f"purchase_price 必须 >=0，收到 {purchase_price!r}",
            "传数字类型的采购单价，例如 25.5",
        )
        ensure(
            suggested_retail_price is None
            or (isinstance(suggested_retail_price, (int, float)) and suggested_retail_price >= 0),
            f"suggested_retail_price 必须 >=0，收到 {suggested_retail_price!r}",
        )
        ensure(
            stock_warning_value is None or (isinstance(stock_warning_value, int) and stock_warning_value >= 0),
            f"stock_warning_value 必须是非负整数，收到 {stock_warning_value!r}",
        )
        payload = {
            "partCode": code_text,
            "name": name_text,
            "purchasePrice": purchase_price,
            "model": model,
            "specification": specification,
            "unit": unit,
            "suggestedRetailPrice": suggested_retail_price,
            "stockWarningValue": stock_warning_value,
            "supplierId": supplier_id,
            "category": category,
            "description": description,
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        return await erp_client.post("/api/parts/create", json_data=payload)
