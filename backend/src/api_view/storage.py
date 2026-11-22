"""会话存储：MongoDB 可用就用它，否则落到本地 JSON 文件。

原来 ``AgentLoader`` 直接依赖 Motor + MongoDBSaver，没装 MongoDB 服务时整个后端
无法启动（连 ``/health`` 都起不来）。这里把"存会话 / 展示消息 / 阶段 trace"
收敛成一个接口，两种实现，Mongo 探测失败时自动降级为本地文件。

降级模式只需要备份一个 JSON 文件；重启后会话还在，适合本地开发和面试演示。
生产用 MongoDB，走同一个接口，业务代码不需要分支。
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from ..agent.log_utils import web_logger

# 本地降级模式的落盘位置（已在 .gitignore 里忽略 .data/）
LOCAL_STATE_PATH = Path(__file__).resolve().parent.parent.parent / ".data" / "state.json"


def _now() -> str:
    return datetime.now().isoformat()


class MongoStorage:
    """MongoDB 实现（motor 异步驱动）。"""

    def __init__(self, db):
        self._db = db

    async def save_display_messages(self, thread_id: str, messages: list) -> None:
        await self._db.display_messages.update_one(
            {"thread_id": thread_id},
            {"$set": {"messages": messages, "updated_at": _now()}},
            upsert=True,
        )

    async def get_display_messages(self, thread_id: str) -> list:
        doc = await self._db.display_messages.find_one({"thread_id": thread_id})
        return doc.get("messages", []) if doc else []

    async def save_conversation(
        self, thread_id: str, user_id: str, title: str = "新对话"
    ) -> None:
        await self._db.conversations.update_one(
            {"thread_id": thread_id},
            {
                "$set": {"user_id": user_id, "title": title, "updated_at": _now()},
                "$setOnInsert": {"created_at": _now()},
            },
            upsert=True,
        )

    async def get_conversations(self, user_id: str) -> list:
        cursor = self._db.conversations.find({"user_id": user_id}).sort("updated_at", -1)
        conversations = []
        async for doc in cursor:
            doc["_id"] = str(doc["_id"])
            conversations.append(doc)
        return conversations

    async def get_conversation_user_id(self, thread_id: str) -> Optional[str]:
        doc = await self._db.conversations.find_one(
            {"thread_id": thread_id}, {"user_id": 1}
        )
        return doc.get("user_id") if doc else None

    async def delete_conversation(self, thread_id: str) -> None:
        await self._db.conversations.delete_one({"thread_id": thread_id})
        await self._db.display_messages.delete_one({"thread_id": thread_id})
        await self._db.harness_traces.delete_one({"thread_id": thread_id})

    async def save_harness_trace(self, thread_id: str, trace: list) -> None:
        await self._db.harness_traces.update_one(
            {"thread_id": thread_id},
            {"$set": {"trace": trace, "updated_at": _now()}},
            upsert=True,
        )


class LocalStorage:
    """本地 JSON 文件实现，接口与 ``MongoStorage`` 一致。"""

    def __init__(self, path: Path = LOCAL_STATE_PATH):
        self._path = path
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- 读写底盘
    def _load(self) -> dict[str, Any]:
        try:
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"conversations": {}, "display_messages": {}, "harness_traces": {}}

    def _dump(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再替换，避免进程被 kill 时留下半个 JSON。
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)

    # ---------------------------------------------------------------- 业务接口
    async def save_display_messages(self, thread_id: str, messages: list) -> None:
        async with self._lock:
            data = self._load()
            data["display_messages"][thread_id] = {
                "messages": messages,
                "updated_at": _now(),
            }
            self._dump(data)

    async def get_display_messages(self, thread_id: str) -> list:
        async with self._lock:
            data = self._load()
        doc = data["display_messages"].get(thread_id) or {}
        return doc.get("messages", [])

    async def save_conversation(
        self, thread_id: str, user_id: str, title: str = "新对话"
    ) -> None:
        async with self._lock:
            data = self._load()
            old = data["conversations"].get(thread_id) or {}
            data["conversations"][thread_id] = {
                "_id": thread_id,
                "thread_id": thread_id,
                "user_id": user_id,
                "title": title,
                "created_at": old.get("created_at") or _now(),
                "updated_at": _now(),
            }
            self._dump(data)

    async def get_conversations(self, user_id: str) -> list:
        async with self._lock:
            data = self._load()
        rows = [c for c in data["conversations"].values() if c.get("user_id") == user_id]
        return sorted(rows, key=lambda c: c.get("updated_at", ""), reverse=True)

    async def get_conversation_user_id(self, thread_id: str) -> Optional[str]:
        async with self._lock:
            data = self._load()
        doc = data["conversations"].get(thread_id) or {}
        return doc.get("user_id")

    async def delete_conversation(self, thread_id: str) -> None:
        async with self._lock:
            data = self._load()
            data["conversations"].pop(thread_id, None)
            data["display_messages"].pop(thread_id, None)
            data["harness_traces"].pop(thread_id, None)
            self._dump(data)

    async def save_harness_trace(self, thread_id: str, trace: list) -> None:
        async with self._lock:
            data = self._load()
            data["harness_traces"][thread_id] = {"trace": trace, "updated_at": _now()}
            self._dump(data)


def build_storage() -> tuple[Any, Any, Any]:
    """返回 ``(storage, checkpointer, store)``。

    MongoDB 连不上时：``STORAGE_ALLOW_LOCAL_FALLBACK`` 为真才降级为本地文件 +
    langgraph 内存实现；默认假，生产环境宁可启动失败，不要静默降级成单进程存储。
    """
    from ..agent.env_utils import get_env_bool, mongo_available
    from .web_config import MONGODB_URI, MONGODB_DB_NAME, get_db

    if mongo_available(MONGODB_URI):
        try:
            from langgraph.checkpoint.mongodb import MongoDBSaver
            from pymongo import MongoClient

            from .mongodb_store import MongoDBStore

            client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=1000)
            web_logger.info("Storage backend: MongoDB")
            return (
                MongoStorage(get_db()),
                MongoDBSaver(client),
                MongoDBStore(
                    uri=MONGODB_URI,
                    db_name=MONGODB_DB_NAME,
                    collection_name="langgraph_store",
                ),
            )
        except Exception as exc:
            # 保留原始原因：认证失败、驱动缺失、索引冲突都会走到这里。
            init_error = exc
            web_logger.warning(f"MongoDB storage init failed ({exc}), using local file")
    else:
        init_error = None

    if not get_env_bool("STORAGE_ALLOW_LOCAL_FALLBACK", False):
        raise RuntimeError(
            f"MongoDB 不可用（{MONGODB_URI}，{init_error or 'ping failed'}）。"
            "生产环境不允许静默降级；本地开发如需单进程存储，"
            "设置 STORAGE_ALLOW_LOCAL_FALLBACK=true。"
        ) from init_error

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore

    web_logger.warning(
        f"MongoDB 不可用（{MONGODB_URI}），已降级为本地存储："
        f"会话/消息落 {LOCAL_STATE_PATH}，checkpointer 与 store 仅在内存。"
        "存储后端在启动时固定，MongoDB 恢复后需要重启才会切回。"
    )
    return LocalStorage(), InMemorySaver(), InMemoryStore()
