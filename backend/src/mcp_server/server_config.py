"""
MCP Server 配置模块
ERP 后端地址 + MCP 监听配置
"""
import os
from dotenv import load_dotenv

# 加载项目根目录 .env # 加载项目根目录 .env（MCP Server 独立运行，需要自己加载）
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '..', '.env'))

# Java ERP 后端地址
ERP_BASE_URL = os.getenv("ERP_BASE_URL", "http://localhost:8081")

# MCP Server 监听配置
MCP_HOST = os.getenv("MCP_HOST", "0.0.0.0")
MCP_PORT = int(os.getenv("MCP_PORT", "9000"))

# HTTP 客户端配置
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "30"))
HTTP_MAX_CONNECTIONS = int(os.getenv("HTTP_MAX_CONNECTIONS", "20"))

# 分页参数上限：真正的上下文防线在这里，比事后截断便宜
MAX_PAGE_SIZE = int(os.getenv("MCP_MAX_PAGE_SIZE", "100"))

# 单次工具结果的输出预算（按 token 估算，中文约 1.5 token/字）
MCP_RESULT_MAX_TOKENS = int(os.getenv("MCP_RESULT_MAX_TOKENS", "3000"))
MCP_RESULT_MAX_CHARS = int(os.getenv("MCP_RESULT_MAX_CHARS", "8000"))

# 超预算时把全量结果落盘，信封里只给路径；留空表示不落盘
MCP_RESULT_DUMP_DIR = os.getenv("MCP_RESULT_DUMP_DIR", "").strip()
