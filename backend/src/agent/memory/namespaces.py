"""Store 命名空间。

    ("user-preferences", <user_id>)      偏好字典（注入 system_prompt）
    ("memories", <user_id>, "episodic")  情节摘要（每条会话一条）
    ("memories", "org", "policies")      组织级只读策略（预留）
    ("memories", <user_id>, "semantic")  旧语义命名空间，只在一次性迁移时读
"""
from __future__ import annotations

from typing import Optional, Tuple

ROOT = "memories"

SEMANTIC = "semantic"      # 旧语义记忆命名空间（仅迁移时读取）
EPISODIC = "episodic"
PROCEDURAL = "procedural"
POLICIES = "policies"

ORG_ID = "org"
PREFERENCES_ROOT = "user-preferences"
PREFERENCES_KEY = "preferences"
EPISODIC_KEY_PREFIX = "ep_"


def preferences_ns(user_id: str) -> Tuple[str, str]:
    return (PREFERENCES_ROOT, user_id or "default_user")


def episodic_ns(user_id: str) -> Tuple[str, str, str]:
    return (ROOT, user_id or "default_user", EPISODIC)


def semantic_ns(user_id: str) -> Tuple[str, str, str]:
    """旧三层记忆的语义命名空间，只为一次性迁移保留。"""
    return (ROOT, user_id or "default_user", SEMANTIC)


def org_policies_ns() -> Tuple[str, str, str]:
    return (ROOT, ORG_ID, POLICIES)


def parse(namespace) -> dict:
    """把命名空间解析成结构化信息，解析不出来时给出安全的默认值。"""
    parts = [str(p) for p in (namespace or ())]
    info = {
        "root": parts[0] if parts else "",
        "scope": parts[1] if len(parts) > 1 else "",
        "type": parts[2] if len(parts) > 2 else "",
    }
    info["is_memory"] = info["root"] == ROOT
    info["is_org"] = info["is_memory"] and info["scope"] == ORG_ID
    return info


def user_of(namespace) -> Optional[str]:
    info = parse(namespace)
    if info["is_memory"] and not info["is_org"]:
        return info["scope"] or None
    return None
