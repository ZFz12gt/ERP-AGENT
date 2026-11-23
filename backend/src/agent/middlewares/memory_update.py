"""一轮对话结束后的记忆写入：偏好合并 + 情节归档。

纯规则，不调 LLM；写完让注入缓存失效；异常一律吞掉，不影响对话。
"""
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime

from ..log_utils import middleware_logger
from ..memory.config import DEFAULT_MEMORY_CONFIG, MemoryConfig
from ..memory.extractor import CHART_KEYWORDS, OUTPUT_KEYWORDS, extract_preferences, summarize_episode
from ..memory.keeper import MemoryKeeper
from ..memory.run_config import current_thread_id
from .warm_memory import invalidate as invalidate_warm_brief

# 闲聊不占记忆位：情节只存 50 条，问候会把真正干过活的摘要挤出去。
MIN_TASK_GOAL_CHARS = 10


class MemoryUpdateMiddleware(AgentMiddleware):
    """偏好提取 + 情节归档中间件。"""

    # 保留旧常量，避免其它模块引用失效
    CHART_KEYWORDS = CHART_KEYWORDS
    OUTPUT_KEYWORDS = OUTPUT_KEYWORDS

    def __init__(self, store=None, user_id: str = "default_user",
                 config: MemoryConfig | None = None):
        self._store = store
        self._user_id = user_id or "default_user"
        self._config = config or DEFAULT_MEMORY_CONFIG
        self.tools = []

    @property
    def name(self) -> str:
        return "MemoryUpdateMiddleware"

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """抽取偏好 + 归档情节。任何异常都不能影响主流程。"""
        if self._store is None:
            return None

        messages = state.get("messages", []) if isinstance(state, dict) else []
        if not messages:
            return None

        keeper = MemoryKeeper(self._store, self._user_id, self._config)
        thread_id = self._thread_id(runtime)
        wrote = False

        # 1. 偏好：只消费最后一条用户消息，避免把历史轮次里的旧偏好再写一遍。
        try:
            start = next((i for i in range(len(messages) - 1, -1, -1)
                          if getattr(messages[i], "type", "") == "human"), len(messages))
            current = messages[start:]
            updates = extract_preferences(current, self._config)
            if updates:
                keeper.merge_preferences(updates)
                wrote = True
                middleware_logger.info(f"User preferences merged: {sorted(updates)}")
        except Exception as exc:
            middleware_logger.warning(f"Failed to update user preferences: {exc}")

        # 2. 情节：一轮会话一条，同一 thread 幂等覆盖。
        try:
            if thread_id:
                digest = summarize_episode(messages, self._config, thread_id=thread_id)
                if self._worth_remembering(digest) and keeper.add_episode(
                    thread_id,
                    goal=digest.get("goal", ""),
                    summary=digest.get("summary", ""),
                    task_type=digest.get("task_type", "general"),
                    tags=digest.get("tags"),
                    tools=digest.get("tools"),
                ):
                    wrote = True
        except Exception as exc:
            middleware_logger.warning(f"Failed to archive episode: {exc}")

        if wrote:
            invalidate_warm_brief(self._user_id)
        return None

    @staticmethod
    def _thread_id(runtime: Runtime) -> str:
        return current_thread_id(runtime)

    @staticmethod
    def _worth_remembering(digest: dict) -> bool:
        """调过工具、或者用户目标够长，才值得占一个情节位置。"""
        if not digest or not digest.get("summary"):
            return False
        if digest.get("tools"):
            return True
        return len(str(digest.get("goal") or "")) >= MIN_TASK_GOAL_CHARS
