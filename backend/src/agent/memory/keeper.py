"""记忆读写门面（MemoryKeeper）。

每位用户只有两个 Store 文档：
    preferences  稳定偏好 + 最近提问/供应商 + remember 写的备注
    episode      每条会话一条摘要

对外只依赖 Store 的 get/put/search/delete，测试可用内存假 Store。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import namespaces as ns
from .config import DEFAULT_MEMORY_CONFIG, MemoryConfig

# 会进偏好字典并注入 system_prompt 的稳定偏好。
STABLE_PREFERENCE_KEYS = (
    "preferred_chart_type",
    "preferred_output",
    "preferred_currency",
    "preferred_language",
)

_PREFERENCE_LABELS = {
    "preferred_chart_type": "图表类型偏好",
    "preferred_output": "输出格式偏好",
    "preferred_currency": "计价货币偏好",
    "preferred_language": "回复语言偏好",
}

NOTES_KEY = "notes"
NOTES_LIMIT = 20
_LEGACY_FLAG = "_legacy_folded"


def now_iso() -> str:
    # 微秒级：同一秒内连续写入多条时要能排序（淘汰最旧靠它）
    return datetime.now().isoformat(timespec="microseconds")


def _clip(text: str, limit: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"


def _merge_value(old: Any, new: Any, cap: int) -> Any:
    """合并偏好字段：列表取并集（新的在前、去重、限长），标量直接覆盖。"""
    if isinstance(old, list) or isinstance(new, list):
        merged: List[Any] = []
        for value in list(new if isinstance(new, list) else [new]) + list(
            old if isinstance(old, list) else [old]
        ):
            if value and value not in merged:
                merged.append(value)
        return merged[:cap]
    return new


def _entry_value(entry: Any) -> Any:
    return getattr(entry, "value", None)


class MemoryKeeper:
    """一位用户的记忆管家。中间件、工具都只通过它读写记忆。"""

    def __init__(self, store: Any, user_id: str, config: Optional[MemoryConfig] = None):
        self._store = store
        self.user_id = user_id or "default_user"
        self.config = config or DEFAULT_MEMORY_CONFIG
        # Store 异常被吞掉了（不能打断对话），这个标记告诉调用方结果不可信。
        self.degraded = False

    @property
    def available(self) -> bool:
        return self._store is not None

    # ============================================================
    # 偏好字典
    # ============================================================

    def load_preferences(self) -> Dict[str, Any]:
        """读偏好字典。旧三层记忆的语义条目会被折进 ``notes``（只做一次）。"""
        if not self.available:
            return {}
        try:
            raw = self._store.get(ns.preferences_ns(self.user_id), ns.PREFERENCES_KEY)
        except Exception:
            self.degraded = True
            return {}
        value = _entry_value(raw)
        prefs = dict(value) if isinstance(value, dict) else {}
        if not prefs.get(_LEGACY_FLAG):
            prefs = self._fold_legacy_semantic(prefs)
        # 内部标记不外泄。
        prefs.pop(_LEGACY_FLAG, None)
        return prefs

    def save_preferences(self, preferences: Dict[str, Any]) -> bool:
        if not self.available:
            return False
        payload = {k: v for k, v in dict(preferences or {}).items() if k != _LEGACY_FLAG}
        payload[_LEGACY_FLAG] = True
        try:
            self._store.put(ns.preferences_ns(self.user_id), ns.PREFERENCES_KEY, payload)
        except Exception:
            return False
        return True

    def merge_preferences(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """合并偏好增量：先读、再合并、最后整体写回（不能拿增量直接覆盖）。"""
        if not self.available or not updates:
            return self.load_preferences()

        merged = self.load_preferences()
        for field, value in updates.items():
            if field == NOTES_KEY:
                continue
            cap = (
                self.config.max_recent_suppliers
                if field == "recent_suppliers"
                else self.config.max_recent_queries
                if field == "recent_queries"
                else 20
            )
            merged[field] = _merge_value(merged.get(field), value, cap)
        self.save_preferences(merged)
        return merged

    # ============================================================
    # 显式写入（remember 工具）
    # ============================================================

    def remember(self, content: str, key: str = "", kind: str = "semantic") -> Dict[str, Any]:
        """把一条内容写进偏好字典的 ``notes``；同一 ``key`` 覆盖旧值。"""
        content = (content or "").strip()
        if not self.available or not content:
            return {}

        key = (key or "").strip() or _slug(content)
        prefs = self.load_preferences()
        notes = [n for n in (prefs.get(NOTES_KEY) or []) if isinstance(n, dict)]
        notes = [n for n in notes if n.get("key") != key]
        notes.insert(0, {
            "key": key,
            "content": content,
            "kind": kind or "semantic",
            "created_at": now_iso(),
        })
        prefs[NOTES_KEY] = notes[:NOTES_LIMIT]
        # 稳定偏好 key 同时落到顶层字段，注入时不依赖 notes
        if key in STABLE_PREFERENCE_KEYS:
            prefs[key] = content
        if not self.save_preferences(prefs):
            return {}
        return {"key": key, "content": content}

    # ============================================================
    # 情节摘要
    # ============================================================

    def add_episode(
        self,
        thread_id: str,
        *,
        goal: str = "",
        summary: str = "",
        task_type: str = "general",
        tags: Optional[Sequence[str]] = None,
        tools: Optional[Sequence[str]] = None,
    ) -> Optional[dict]:
        """同一 thread 幂等写入一条情节摘要；条数超过上限时淘汰最旧的。"""
        if not self.available or not thread_id:
            return None

        doc = {
            "thread_id": thread_id,
            "goal": _clip(goal, 200),
            "summary": _clip(summary or goal or "（无摘要）", self.config.episode_summary_chars),
            "task_type": task_type or "general",
            "tags": sorted({str(t) for t in (tags or []) if t}),
            "tools": [str(t) for t in (tools or [])][:20],
            "updated_at": now_iso(),
            "created_at": now_iso(),
        }
        key = f"{ns.EPISODIC_KEY_PREFIX}{thread_id}"
        try:
            existing = _entry_value(self._store.get(ns.episodic_ns(self.user_id), key))
            if isinstance(existing, dict) and existing.get("created_at"):
                doc["created_at"] = existing["created_at"]
            self._store.put(ns.episodic_ns(self.user_id), key, doc)
        except Exception:
            return None

        self._trim_episodes()
        return doc

    def recent_episodes(
        self,
        days: Optional[int] = None,
        now: Optional[datetime] = None,
    ) -> List[dict]:
        """按时间倒序返回最近的情节摘要（默认只看注入窗口内的）。"""
        limit_days = self.config.warm_episode_days if days is None else days
        return self._episodes(self._episodic_entries(), limit_days, now)

    def all_episodes(self, now: Optional[datetime] = None) -> List[dict]:
        """全部情节摘要（不按天数过滤），供 read_memory 检索用。"""
        return self._episodes(self._episodic_entries(), None, now)

    def _episodes(
        self,
        entries: List[Any],
        limit_days: Optional[int],
        now: Optional[datetime],
    ) -> List[dict]:
        now_dt = now or datetime.now()
        episodes: List[dict] = []
        for entry in entries:
            doc = _entry_value(entry)
            if not isinstance(doc, dict) or not doc.get("summary"):
                continue
            age = _age_days(doc.get("created_at"), now_dt)
            if limit_days is not None and age is not None and age > limit_days:
                continue
            episodes.append(doc)
        episodes.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
        return episodes

    def _episodic_entries(self) -> List[Any]:
        try:
            return list(self._store.search(ns.episodic_ns(self.user_id)) or [])
        except Exception:
            self.degraded = True
            return []

    def _trim_episodes(self) -> None:
        """超过 max_episodes 时删最旧的（替代原来的遗忘扫描）。"""
        entries = self._episodic_entries()
        if len(entries) <= self.config.max_episodes:
            return
        dated: List[Tuple[str, Any]] = [
            (str((_entry_value(e) or {}).get("created_at") or ""), e) for e in entries
        ]
        dated.sort(key=lambda pair: pair[0], reverse=True)
        for _, entry in dated[self.config.max_episodes:]:
            try:
                self._store.delete(ns.episodic_ns(self.user_id), getattr(entry, "key", ""))
            except Exception:
                pass

    # ============================================================
    # 注入（system_prompt 段落）
    # ============================================================

    def build_warm_brief(self, now: Optional[datetime] = None) -> str:
        """生成注入 system_prompt 的记忆段落（只放高信号内容，体积有界）。"""
        if not self.available:
            return ""
        prefs = self.load_preferences()
        lines: List[str] = []

        for key in STABLE_PREFERENCE_KEYS:
            value = prefs.get(key)
            if value:
                lines.append(f"- {_PREFERENCE_LABELS.get(key, key)}：{value}")

        for note in prefs.get(NOTES_KEY) or []:
            if len([l for l in lines if l.startswith("- 记住的")]) >= 3:
                break
            if not isinstance(note, dict) or not note.get("content"):
                continue
            if note.get("key") in STABLE_PREFERENCE_KEYS:
                continue  # 已经作为稳定偏好注入过了，不重复
            lines.append(
                f"- 记住的{note.get('key') or '备注'}："
                f"{_clip(str(note['content']), self.config.warm_brief_chars)}"
            )

        for episode in self.recent_episodes(now=now)[: self.config.max_warm_episodes]:
            lines.append(
                f"- 近期任务：{_clip(episode.get('summary', ''), self.config.warm_brief_chars)}"
            )
        return "\n".join(lines)

    # ============================================================
    # 按需检索（read_memory 工具）
    # ============================================================

    def search(self, query: str, k: Optional[int] = None) -> List[Tuple[str, float]]:
        """子串/二元组命中计数，不是 BM25；记忆只有几十条时够用。"""
        if not self.available or not query:
            return []
        grams = _grams(query)
        if not grams:
            return []

        candidates: List[str] = []
        prefs = self.load_preferences()
        for key in STABLE_PREFERENCE_KEYS:
            if prefs.get(key):
                candidates.append(f"{_PREFERENCE_LABELS.get(key, key)}：{prefs[key]}")
        for field in ("recent_queries", "recent_suppliers"):
            for value in prefs.get(field) or []:
                candidates.append(str(value))
        for note in prefs.get(NOTES_KEY) or []:
            if isinstance(note, dict) and note.get("content"):
                candidates.append(str(note["content"]))
        for episode in self.all_episodes():
            candidates.append(str(episode.get("summary") or ""))

        scored: List[Tuple[str, float]] = []
        for text in dict.fromkeys(candidates):  # 去重：同一内容可能在偏好和备注里各存一份
            lowered = text.lower()
            hits = sum(1 for g in grams if g in lowered)
            if hits:
                scored.append((text, hits / len(grams)))
        scored.sort(key=lambda pair: pair[1], reverse=True)
        return scored[: (k or self.config.retrieval_k)]

    def search_text(self, query: str, k: Optional[int] = None) -> str:
        hits = self.search(query, k=k)
        if not hits:
            return "没有找到相关的历史记忆。"
        lines = [f"{i}. {_clip(text, 200)}" for i, (text, _) in enumerate(hits, 1)]
        return "检索到的历史记忆：\n" + "\n".join(lines)

    # ============================================================
    # 旧数据迁移（一次性）
    # ============================================================

    def _fold_legacy_semantic(self, prefs: Dict[str, Any]) -> Dict[str, Any]:
        """把三层记忆时代 ``memories/<uid>/semantic`` 的有效条目折进偏好字典。

        只读一次：折完就打 ``_legacy_folded`` 标记，之后不再访问旧命名空间。
        """
        merged = dict(prefs)
        notes = [n for n in (merged.get(NOTES_KEY) or []) if isinstance(n, dict)]
        try:
            entries = list(self._store.search(ns.semantic_ns(self.user_id)) or [])
        except Exception:
            entries = []

        for entry in entries:
            doc = _entry_value(entry)
            if not isinstance(doc, dict) or doc.get("invalidated_at"):
                continue
            content, key = doc.get("content"), str(doc.get("key") or "")
            if not content:
                continue
            if key in STABLE_PREFERENCE_KEYS:
                merged.setdefault(key, content)
            if not any(n.get("content") == content for n in notes):
                notes.append({
                    "key": key or "legacy",
                    "content": str(content),
                    "kind": "semantic",
                    "created_at": doc.get("created_at") or now_iso(),
                })
        if notes:
            merged[NOTES_KEY] = notes[:NOTES_LIMIT]
        self.save_preferences(merged)
        return merged


# ---------------------------------------------------------------- 工具函数

def _slug(text: str, limit: int = 40) -> str:
    safe = re.sub(r"\s+", "_", (text or "").strip())
    return safe[:limit].strip("_") or "note"


def _grams(text: str) -> List[str]:
    """中英文混排的粗粒度切词：英文按单词、中文按二元组。"""
    lowered = (text or "").lower()
    words = [w for w in re.findall(r"[a-z0-9]{2,}", lowered)]
    cjk = "".join(re.findall(r"[\u4e00-\u9fff]", lowered))
    bigrams = [cjk[i: i + 2] for i in range(len(cjk) - 1)]
    return list(dict.fromkeys(words + bigrams))


def _age_days(stamp: Any, now: datetime) -> Optional[float]:
    try:
        return max(0.0, (now - datetime.fromisoformat(str(stamp))).total_seconds() / 86400.0)
    except (TypeError, ValueError):
        return None
