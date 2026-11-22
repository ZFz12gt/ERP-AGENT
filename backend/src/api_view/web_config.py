"""
MongoDB 连接配置
Motor AsyncIOMotorClient 连接。

注意：MongoDB 是**可选**依赖。连不上时 `storage.build_storage()` 会降级到
本地 JSON 文件 + langgraph 内存实现，服务照常启动。
"""

from motor.motor_asyncio import AsyncIOMotorClient

from ..agent.env_utils import get_env, tcp_reachable

MONGODB_URI = get_env("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = get_env("MONGODB_DB_NAME", "erp_agent")

# 全局 Motor 客户端
_client: AsyncIOMotorClient = None


def mongo_available(uri: str = MONGODB_URI, timeout: float = 0.8) -> bool:
    """快速探测 MongoDB 是否可连（只看能否建 TCP，不跑认证）。

    启动时探测一次就够；失败就降级，而不是把整个后端拖死。
    """
    return tcp_reachable(uri, default_port=27017, timeout=timeout)


def get_mongo_client() -> AsyncIOMotorClient:
    """获取 MongoDB 异步客户端"""
    global _client
    if _client is None:
        _client = AsyncIOMotorClient(MONGODB_URI)
    return _client


def get_db():
    """获取数据库实例"""
    return get_mongo_client()[MONGODB_DB_NAME]


async def close_mongo_client():
    """关闭 MongoDB 连接"""
    global _client
    if _client:
        _client.close()
        _client = None
