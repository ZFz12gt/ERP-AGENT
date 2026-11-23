"""用户记忆：偏好字典 + 情节摘要，两者都注入 system_prompt。

对外只有 ``MemoryKeeper``（读写）和 ``MemoryConfig``（参数）。
本包不依赖 langchain / pymongo，可单独测试。
"""
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from .keeper import MemoryKeeper, STABLE_PREFERENCE_KEYS
from .namespaces import (
    EPISODIC,
    PROCEDURAL,
    SEMANTIC,
    episodic_ns,
    org_policies_ns,
    preferences_ns,
    semantic_ns,
)

__all__ = [
    "MemoryKeeper",
    "MemoryConfig",
    "DEFAULT_MEMORY_CONFIG",
    "STABLE_PREFERENCE_KEYS",
    "SEMANTIC", "EPISODIC", "PROCEDURAL",
    "preferences_ns", "episodic_ns", "semantic_ns", "org_policies_ns",
]
