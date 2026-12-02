"""
MCP Server 入口
FastMCP 实例创建，注册所有 tools，SSE 传输协议
"""
import sys
import os

# 确保项目根目录在 path 中
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))

# Windows 中文控制台/重定向到文件时默认 GBK，日志里的 emoji 会抛
# UnicodeEncodeError 直接结束进程（服务起不来）。统一成 UTF-8。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from fastmcp import FastMCP
from src.mcp_server.server_config import MCP_HOST, MCP_PORT
from src.mcp_server.tools.suppliers_tools import register_supplier_tools
from src.mcp_server.tools.parts_tools import register_parts_tools
from src.mcp_server.tools.order_tools import register_order_tools
from src.mcp_server.tools.inventory_tools import register_inventory_tools

# 创建 MCP Server 实例
mcp = FastMCP(
    name="ERP-Procurement-MCP",
    instructions=(
        "摩托车零部件采购管理系统 MCP 网关，提供供应商、零部件、订单、库存查询和管理能力。"
        "所有工具返回同一个信封 JSON："
        "{ok, code, error_type, message, hint, data, meta, artifacts}，空字段不输出。"
        "ok=true 时读 data；分页接口的 meta 里有 total/returned，用它判断要不要翻页。"
        "ok=false 时先看 error_type：param=参数写错了，按 hint 修正后重试；"
        "business=ERP 明确拒绝（如编码重复、库存不足、状态非法），先查证再换策略，不要原样重发；"
        "system=后端不可用或工具内部异常，hint 里会说明是否值得重试一次。"
        "meta.truncated=true 表示结果被裁剪，需要全量请翻页或收窄查询条件。"
    ),
)

# 注册所有工具
register_supplier_tools(mcp)
register_parts_tools(mcp)
register_order_tools(mcp)
register_inventory_tools(mcp)


if __name__ == "__main__":
    print(f"🚀 Starting MCP Server on {MCP_HOST}:{MCP_PORT} (SSE transport)")
    mcp.run(transport="sse", host=MCP_HOST, port=MCP_PORT)
