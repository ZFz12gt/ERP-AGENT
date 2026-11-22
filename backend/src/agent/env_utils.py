"""
环境变量加载工具
从项目根目录 .env 文件加载环境变量到 os.environ
"""

import os
import time
from pathlib import Path

from dotenv import load_dotenv


def load_env():
    """加载项目根目录的 .env 文件"""
    project_root = Path(__file__).parent.parent.parent
    env_file = project_root / ".env"
    if env_file.exists():
        # override=False：真实环境变量优先于 .env，否则部署平台注入的配置会被
        # 仓库里的 .env 默写覆盖。
        load_dotenv(env_file, override=False)
    else:
        print(f"⚠️ .env file not found at {env_file}")


def get_env(key: str, default: str | None = None) -> str | None:
    """获取环境变量"""
    return os.getenv(key, default)


def get_env_int(key: str, default: int = 0) -> int:
    """获取整数环境变量"""
    return int(os.getenv(key, str(default)))


def get_env_bool(key: str, default: bool = False) -> bool:
    """获取布尔环境变量（1/true/yes/on 视为真，其余视为假）"""
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


_mongo_ok = False
_mongo_ok_at = 0.0
_MONGO_PROBE_TTL = 30.0
_MONGO_PROBE_TIMEOUT_MS = 300


def mongo_available(uri: str) -> bool:
    """MongoDB 是否可读写（admin ping），结果缓存 30 秒。

    不用 TCP 探测判断可用性：端口能连不等于能读写（认证失败、副本集无主、
    磁盘只读都能过 TCP）。300ms 上限按同 VPC/本机估算，跨地域部署需要调大。

    ``uri`` 必传：默认值只在 agent/config.py 和 api_view/web_config.py 各维护一份。
    """
    global _mongo_ok, _mongo_ok_at
    if time.monotonic() - _mongo_ok_at < _MONGO_PROBE_TTL:
        return _mongo_ok

    from pymongo import MongoClient

    try:
        with MongoClient(uri, serverSelectionTimeoutMS=_MONGO_PROBE_TIMEOUT_MS) as client:
            client.admin.command("ping")
        _mongo_ok = True
    except Exception:
        _mongo_ok = False
    _mongo_ok_at = time.monotonic()
    return _mongo_ok


# 模块加载时自动加载 .env
load_env()
# 加载进去之后可以直接通过 os.getenv(key, default) 获取 key是键  default是默认值
