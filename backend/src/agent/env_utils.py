"""
环境变量加载工具
从项目根目录 .env 文件加载环境变量到 os.environ
"""

import os
import socket
from pathlib import Path
from urllib.parse import urlparse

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


def tcp_reachable(uri: str, default_port: int, timeout: float = 0.8) -> bool:
    """探测主机端口是否能建立 TCP 连接（不跑认证）。

    MongoDB 之类的外部依赖在本地经常没起；用一个 0.8 秒的探测决定要不要降级，
    比让整个服务启动失败或每次都等 3 秒超时要合理。
    """
    parsed = urlparse(uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or default_port
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# 模块加载时自动加载 .env
load_env()
# 加载进去之后可以直接通过 os.getenv(key, default) 获取 key是键  default是默认值
