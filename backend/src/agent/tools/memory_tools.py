"""记忆工具：让 Agent 按需检索历史、并显式写入长期记忆。

注入 system_prompt 的只有偏好 + 最近 N 条情节摘要；更早的细节靠 ``read_memory``
按需取用——这是"少量常驻 + 按需检索"的分界线。
"""
from __future__ import annotations

from langchain_core.tools import tool

from ..memory.config import DEFAULT_MEMORY_CONFIG
from ..memory.keeper import MemoryKeeper
from ..memory.namespaces import PROCEDURAL, SEMANTIC
from ..middlewares.warm_memory import invalidate as invalidate_warm_brief
from ..runtime_context import get_current_store, get_current_user_id


@tool
def read_memory(query: str, limit: int = 5) -> str:
    """检索与当前问题相关的历史记忆（跨会话）。

    当出现以下情况时先调用本工具，再回答：
    - 用户提到"上次""之前""之前那家供应商"等跨会话指代
    - 用户问起过去做过的分析、下过的订单、得出的结论
    - 需要沿用用户此前表达过的偏好或约定

    Args:
        query: 检索意图，用自然语言描述要找什么
        limit: 返回条数，默认 5

    Returns:
        命中的历史记忆列表，没有命中会明确说明。
    """
    store = get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法检索历史记忆。"

    user_id = get_current_user_id()
    try:
        keeper = MemoryKeeper(store, user_id, DEFAULT_MEMORY_CONFIG)
        return keeper.search_text(query, k=max(1, min(int(limit or 5), 20)))
    except Exception as exc:
        return f"检索历史记忆失败: {exc}"


@tool
def remember(content: str, key: str = "", memory_type: str = "semantic") -> str:
    """把需要长期记住的信息写进用户记忆，后续会话自动生效。

    当用户说"记住…""以后都…""默认…"时调用本工具，而不是只在当前回答里应付。

    Args:
        content: 要记住的内容，一句话说清楚
        key: 冲突键，同一 key 再次写入会替换旧值，
             例如图表偏好用 preferred_chart_type；留空则按内容自动生成
        memory_type: semantic（事实/偏好，默认）或 procedural（做事的方法/经验）

    Returns:
        写入结果说明。
    """
    store = get_current_store()
    if store is None:
        return "当前没有可用的持久化 Store，无法写入记忆。"

    normalized = (memory_type or "semantic").strip().lower()
    if normalized not in (SEMANTIC, PROCEDURAL):
        return f"不支持的记忆类型: {memory_type}（可选 semantic / procedural）"

    content = (content or "").strip()
    if not content:
        return "记忆内容不能为空。"

    try:
        keeper = MemoryKeeper(store, get_current_user_id(), DEFAULT_MEMORY_CONFIG)
        item = keeper.remember(content, key=key, kind=normalized)
        if not item:
            return "记忆写入失败。"
        invalidate_warm_brief(get_current_user_id())
        return f"已记住（{normalized}）：{content}"
    except Exception as exc:
        return f"写入记忆失败: {exc}"
