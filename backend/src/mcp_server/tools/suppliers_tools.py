"""
供应商管理 MCP 工具
supplier_query / supplier_page / supplier_get / supplier_create / supplier_update_status

返回结构统一由 @erp_tool 产出：{ok, code, error_type, message, hint, data, meta, artifacts}。
"""

from fastmcp import FastMCP

from ..http_base import erp_client
from ..tool_result import check_enum, check_page, ensure, erp_tool, require_text

_STATUS = {1: "合作中", 0: "已停止"}
_CREDIT = {"A": "A 级", "B": "B 级", "C": "C 级", "D": "D 级"}


def register_supplier_tools(mcp: FastMCP):
    """注册供应商管理工具到 MCP Server"""

    @mcp.tool()
    @erp_tool
    async def supplier_query(name: str):
        """根据名称关键字搜索供应商。

        Args:
            name: 供应商名称关键字，例如"博世"、"电装"

        Returns:
            统一信封 JSON，成功时 data 为匹配的供应商列表，meta.returned 为条数。
            列表接口不分页，条数过多时改用 supplier_page。
        """
        keyword = require_text("name", name, '传供应商名称关键字，例如"博世"、"电装"')
        return await erp_client.get("/api/suppliers/search", params={"name": keyword})

    @mcp.tool()
    @erp_tool
    async def supplier_page(
        current: int = 1,
        size: int = 10,
        name: str = None,
        status: int = None,
        credit_rating: str = None,
    ):
        """分页查询供应商列表。

        Args:
            current: 当前页码，默认1
            size: 每页大小，默认10，上限100
            name: 供应商名称（可选，模糊匹配）
            status: 合作状态（可选）：1=合作中, 0=已停止
            credit_rating: 信用评级（可选）：A/B/C/D

        Returns:
            统一信封 JSON，成功时 data 为 {records, total, current, size, pages}，
            meta.total 是总条数——判断要不要翻页看它。
        """
        current, size = check_page(current, size)
        check_enum("status", status, _STATUS)
        check_enum("credit_rating", credit_rating, _CREDIT)
        params = {
            "current": current,
            "size": size,
            "name": name,
            "status": status,
            "creditRating": credit_rating,
        }
        return await erp_client.get("/api/suppliers/page", params=params)

    @mcp.tool()
    @erp_tool
    async def supplier_get(id: int):
        """获取单个供应商的详细信息。

        Args:
            id: 供应商ID

        Returns:
            统一信封 JSON，成功时 data 含 supplierCode, name, contactPerson, phone,
            email, address, creditRating, status。id 不存在时 error_type=business。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "供应商ID从 supplier_page 的结果里取")
        return await erp_client.get(f"/api/suppliers/get/{id}")

    @mcp.tool()
    @erp_tool
    async def supplier_create(
        supplier_code: str,
        name: str,
        contact_person: str = None,
        phone: str = None,
        email: str = None,
        address: str = None,
        credit_rating: str = None,
        status: int = 1,
    ):
        """创建新供应商。

        Args:
            supplier_code: 供应商编码（必填）
            name: 供应商名称（必填）
            contact_person: 联系人
            phone: 联系电话
            email: 邮箱
            address: 地址
            credit_rating: 信用评级 A/B/C/D
            status: 合作状态 1=合作中 0=停止

        Returns:
            统一信封 JSON，成功时 data 为创建后的完整供应商对象。
            编码重复时 error_type=business（code=409），换编码而不是重试。
        """
        code_text = require_text("supplier_code", supplier_code, "供应商编码必须唯一，例如 SUP-001")
        name_text = require_text("name", name)
        check_enum("status", status, _STATUS)
        check_enum("credit_rating", credit_rating, _CREDIT)
        payload = {
            "supplierCode": code_text,
            "name": name_text,
            "contactPerson": contact_person,
            "phone": phone,
            "email": email,
            "address": address,
            "creditRating": credit_rating,
            "status": status,
        }
        payload = {k: v for k, v in payload.items() if v is not None}
        return await erp_client.post("/api/suppliers/create", json_data=payload)

    @mcp.tool()
    @erp_tool
    async def supplier_update_status(id: int, status: int):
        """更新供应商合作状态。

        Args:
            id: 供应商ID
            status: 新状态 1=合作中 0=已停止

        Returns:
            统一信封 JSON，成功时 data 为操作结果。
        """
        ensure(isinstance(id, int) and id >= 1, f"id 必须是正整数，收到 {id!r}", "供应商ID从 supplier_page 的结果里取")
        check_enum("status", status, _STATUS)
        return await erp_client.patch(
            f"/api/suppliers/update-status/{id}", params={"status": status}
        )
