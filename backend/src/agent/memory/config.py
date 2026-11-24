"""记忆参数。只依赖标准库，不装 langchain / pymongo 也能跑测试。"""
from __future__ import annotations

import os
from dataclasses import dataclass


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class MemoryConfig:
    """记忆参数。"""

    # --- 注入（WARM 段落）---
    warm_episode_days: int = 7          # 只注入最近 N 天内的情节摘要
    max_warm_episodes: int = 5          # 最多注入几条近期任务
    warm_brief_chars: int = 160         # 单条摘要注入时的截断长度
    warm_brief_cache_seconds: int = 60  # 注入文本缓存秒数（多实例时即最大陈旧时间）

    # --- 写入 ---
    episode_summary_chars: int = 400    # 情节摘要落库长度
    max_episodes: int = 200             # 每位用户最多保留的情节条数，超出淘汰最旧的
    max_recent_queries: int = 5         # 偏好里保留的最近提问条数
    max_recent_suppliers: int = 10      # 偏好里保留的最近供应商条数

    # --- 工具 ---
    retrieval_k: int = 5                # read_memory 默认返回条数
    memory_tools_enabled: bool = True    # 是否向 Agent 暴露 read_memory / remember

    @classmethod
    def from_env(cls) -> "MemoryConfig":
        return cls(
            warm_episode_days=_env_int("MEMORY_WARM_EPISODE_DAYS", 7),
            max_warm_episodes=_env_int("MEMORY_MAX_WARM_EPISODES", 5),
            warm_brief_chars=_env_int("MEMORY_WARM_BRIEF_CHARS", 160),
            warm_brief_cache_seconds=_env_int("MEMORY_WARM_CACHE_SECONDS", 60),
            episode_summary_chars=_env_int("MEMORY_EPISODE_SUMMARY_CHARS", 400),
            max_episodes=_env_int("MEMORY_MAX_EPISODES", cls.max_episodes),
            max_recent_queries=_env_int("MEMORY_MAX_RECENT_QUERIES", 5),
            max_recent_suppliers=_env_int("MEMORY_MAX_RECENT_SUPPLIERS", 10),
            retrieval_k=_env_int("MEMORY_RETRIEVAL_K", 5),
            memory_tools_enabled=_env_bool("MEMORY_TOOLS_ENABLED", True),
        )


# Load .env when the optional application dependency is installed; the pure
# memory unit tests can still run with only the standard library.
try:
    from .. import env_utils as _env_utils
except ModuleNotFoundError as exc:
    if exc.name != "dotenv":
        raise

DEFAULT_MEMORY_CONFIG = MemoryConfig.from_env()
