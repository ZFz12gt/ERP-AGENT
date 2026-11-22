"""
沙箱生命周期管理（Harness 五态模型）

五态流转：
┌─────────┐    认领     ┌─────────┐    持久化    ┌────────────┐
│  预热池  │ ──────────→ │  已认领  │ ──────────→ │ MongoDB缓存 │
│ (WARM)  │             │ (CLAIMED)│             │  (CACHED)  │
└─────────┘             └─────────┘             └────────────┘
     ↑                       │
     │ 补充预热               │ 故障/超时
     │                       ↓
┌─────────┐             ┌─────────┐
│  新建    │ ←────────── │  销毁    │
│ (CREATE)│   预热池空    │(DESTROY)│
└─────────┘             └─────────┘

设计要点：
- 预热池保持 N 个空闲容器，认领时 < 100ms
- MongoDB 持久化 user→container 映射，服务重启不丢失
- 健康检查 + 自动重建故障容器
- 超时回收闲置沙箱（默认 30 分钟）
"""

import os
import threading
import time
import uuid
from datetime import datetime, timedelta
from typing import Optional

from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..config import SANDBOX_IDLE_TIMEOUT_MINUTES, SANDBOX_WARM_POOL_SIZE
from ..env_utils import tcp_reachable
from ..log_utils import sandbox_logger
from ..observability import measured
from .custom_opensandbox import CustomOpenSandbox
from .sandbox_setup import SandboxConfig, create_secure_sandbox

# 本实例标识：写进 Mongo 的 owner 字段，用来判断租约是不是自己的。
INSTANCE_ID = uuid.uuid4().hex[:8]
LEASE_SECONDS = 120
LEASE_WAIT_SECONDS = 3.0

_MONGO_ENABLED: bool | None = None
_DOCKER_ENABLED: bool | None = None
_mongo_client: MongoClient | None = None
_collection = None
_indexes_ready = False


def _lease_deadline() -> datetime:
    return datetime.now() + timedelta(seconds=LEASE_SECONDS)


def _cache():
    """sandbox_cache 集合（懒建连 + 懒建唯一索引）；Mongo 不可用返回 None。"""
    global _mongo_client, _collection, _indexes_ready
    if not _mongo_enabled():
        return None
    if _collection is None:
        _mongo_client = MongoClient(
            (os.getenv("MONGODB_URI") or "mongodb://localhost:27017"),
            serverSelectionTimeoutMS=3000,
        )
        _collection = _mongo_client[
            (os.getenv("MONGODB_DB_NAME") or "erp_agent")
        ].sandbox_cache
    if not _indexes_ready:
        try:
            # 唯一索引是租约的前提：抢不到时 upsert 会撞它，而不是插出重复文档。
            _collection.create_index("user_id", unique=True)
            _indexes_ready = True
        except Exception as exc:
            sandbox_logger.warning(f"sandbox_cache index unavailable: {exc}")
    return _collection


def _docker_enabled() -> bool:
    """探测 Docker daemon，只探一次。

    daemon 没启动时，后台维护线程原本每 60 秒重试建容器并打一条 ERROR，
    本地开发时日志会被刷满。探测失败就整个禁用沙箱，由调用方回退到
    LocalShell，而不是无休止重试。
    """
    global _DOCKER_ENABLED
    if _DOCKER_ENABLED is None:
        try:
            import docker

            client = docker.from_env()
            client.ping()
            client.close()
            _DOCKER_ENABLED = True
        except Exception as exc:
            _DOCKER_ENABLED = False
            sandbox_logger.warning(
                f"Docker daemon 不可用（{type(exc).__name__}），沙箱已禁用，"
                "Agent 将回退到 LocalShell；图表/文档生成需启动 Docker"
            )
    return _DOCKER_ENABLED


def _mongo_enabled() -> bool:
    """MongoDB 在本地常常没起。探测一次并缓存，避免每次认领都等 3 秒超时。"""
    global _MONGO_ENABLED
    if _MONGO_ENABLED is None:
        _MONGO_ENABLED = tcp_reachable(
            (os.getenv("MONGODB_URI") or "mongodb://localhost:27017"),
            default_port=27017,
        )
        if not _MONGO_ENABLED:
            sandbox_logger.warning(
                "MongoDB unavailable, sandbox cache disabled (user→container "
                "mapping stays in memory)"
            )
    return _MONGO_ENABLED

# ============================================================
# 沙箱状态枚举
# ============================================================


class SandboxState:
    WARM = "warm"  # 预热池中的空闲容器
    CLAIMED = "claimed"  # 已分配给用户
    CACHED = "cached"  # 已持久化到 MongoDB
    CREATING = "creating"  # 正在创建中
    DESTROYED = "destroyed"  # 已销毁


# ============================================================
# 沙箱元数据
# ============================================================


class SandboxEntry:
    """沙箱条目（跟踪容器的完整生命周期）"""

    def __init__(
        self,
        sandbox: CustomOpenSandbox,
        user_id: str = "",
        state: str = SandboxState.WARM,
    ):
        self.sandbox = sandbox
        self.user_id = user_id
        self.state = state
        self.created_at = datetime.now()
        self.claimed_at: datetime | None = None
        self.last_active_at = datetime.now()
        self.active_runs = 0

    def touch(self):
        """更新活跃时间"""
        self.last_active_at = datetime.now()

    @property
    def container_name(self) -> str:
        return self.sandbox.container_name

    @property
    def container_id(self) -> str:
        return self.sandbox.container_id

    def is_healthy(self) -> bool:
        """检查容器是否健康"""
        return self.sandbox.ping()

    def to_dict(self) -> dict:
        """序列化为字典（用于 MongoDB 存储）"""
        return {
            "container_name": self.container_name,
            "container_id": self.container_id,
            "user_id": self.user_id,
            "state": self.state,
            "created_at": self.created_at.isoformat(),
            "claimed_at": self.claimed_at.isoformat() if self.claimed_at else None,
            "last_active_at": self.last_active_at.isoformat(),
            "active_runs": self.active_runs,
        }


# ============================================================
# 沙箱生命周期管理器
# ============================================================


class SandboxManager:
    """
    沙箱生命周期管理器（Harness 五态模型）

    核心职责：
    1. 预热池管理：保持 N 个空闲容器随时可用
    2. 认领机制：用户请求时从预热池快速分配
    3. MongoDB 缓存：持久化 user→container 映射
    4. 自动新建：预热池空时按需创建
    5. 超时回收 + 故障自动重建
    """

    _instance: Optional["SandboxManager"] = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(
        self,
        warm_pool_size: int | None = None,
        idle_timeout_minutes: int | None = None,
    ):
        if self._initialized:
            return
        self._initialized = True

        # --- 核心状态 ---
        self._entries: dict[str, SandboxEntry] = {}  # container_name → entry
        self._user_map: dict[str, str] = {}  # user_id → container_name
        self._warm_creating = 0  # 避免并发补池超量创建

        # --- 配置 ---
        self._warm_pool_size = (
            SANDBOX_WARM_POOL_SIZE if warm_pool_size is None else warm_pool_size
        )
        effective_idle_timeout = (
            SANDBOX_IDLE_TIMEOUT_MINUTES
            if idle_timeout_minutes is None
            else idle_timeout_minutes
        )
        self._idle_timeout = timedelta(minutes=effective_idle_timeout)
        self._lock = threading.Lock()

        sandbox_logger.info(
            f"SandboxManager initialized (warm_pool={self._warm_pool_size}, "
            f"idle_timeout={effective_idle_timeout}min)"
        )

    # ============================================================
    # 预热池管理
    # ============================================================

    def ensure_warm_pool(self):
        """确保预热池中有足够的空闲容器"""
        if not _docker_enabled():
            return
        with self._lock:
            warm_count = sum(
                1 for e in self._entries.values() if e.state == SandboxState.WARM
            )

            needed = self._warm_pool_size - warm_count - self._warm_creating
            if needed <= 0:
                return
            self._warm_creating += needed

            sandbox_logger.info(f"Warm pool refill: need {needed} more containers")

        # 在锁外创建容器（避免长时间持有锁）
        for i in range(needed):
            try:
                entry = self._create_warm_container()
                with self._lock:
                    self._entries[entry.container_name] = entry
                sandbox_logger.info(
                    f"Warm pool container created: {entry.container_name}"
                )
            except Exception as e:
                sandbox_logger.error(f"Failed to create warm pool container: {e}")
            finally:
                with self._lock:
                    self._warm_creating = max(0, self._warm_creating - 1)

    def _create_warm_container(self) -> SandboxEntry:
        """创建一个预热容器"""
        # 生成唯一容器名
        name = f"erp-sandbox-warm-{uuid.uuid4().hex[:12]}"

        # python:3.11-slim 已带 Python；图表和 Skill 依赖按需安装到
        # /workspace/python-packages，预热阶段不做耗时网络安装。
        config = SandboxConfig(name=name)
        sandbox = create_secure_sandbox(config)
        sandbox.execute(
            "mkdir -p /workspace /workspace/data /workspace/analysis "
            "/workspace/output /skills"
        )

        return SandboxEntry(sandbox=sandbox, state=SandboxState.WARM)

    # ============================================================
    # 认领机制（用户请求沙箱）
    # ============================================================

    def get_sandbox(self, user_id: str) -> CustomOpenSandbox:
        """
        获取用户的沙箱实例

        优先级：
        1. 已有且健康 → 直接返回
        2. MongoDB 有缓存且健康 → 恢复
        3. 预热池有空闲 → 认领
        4. 新建容器

        Docker daemon 不可用时直接抛错，由 ``create_main_agent`` 捕获并回退
        到 LocalShell（不在这里做隐含降级，避免调用方以为拿到了容器）。
        """
        if not _docker_enabled():
            raise RuntimeError("Docker daemon not available")

        with self._lock:
            # 1. 检查用户是否已有沙箱
            container_name = self._user_map.get(user_id)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                if entry.is_healthy():
                    entry.touch()
                    sandbox_logger.debug(f"Returning existing sandbox for {user_id}")
                    return entry.sandbox
                else:
                    # 容器故障，清理并重建
                    sandbox_logger.warning(
                        f"Sandbox unhealthy for {user_id}, will rebuild"
                    )
                    self._remove_entry(entry)

        # 2. 先抢租约，再决定接手哪个容器。
        self._claim_lease_or_wait(user_id)

        restored = self._attach_cached(user_id)
        if restored:
            return restored

        # 3. 尝试从预热池认领
        claimed = self._claim_from_warm_pool(user_id)
        if claimed:
            return claimed

        # 4. 新建容器
        sandbox_logger.info(f"No warm/cached sandbox for {user_id}, creating new")
        return self._create_for_user(user_id)

    @measured("sandbox.claim_attempt")
    def _claim_from_warm_pool(self, user_id: str) -> CustomOpenSandbox | None:
        """从预热池中认领一个空闲容器"""
        with self._lock:
            for entry in self._entries.values():
                if entry.state == SandboxState.WARM and entry.is_healthy():
                    # 认领！
                    entry.user_id = user_id
                    entry.state = SandboxState.CLAIMED
                    entry.claimed_at = datetime.now()
                    entry.touch()
                    self._user_map[user_id] = entry.container_name

                    sandbox_logger.info(
                        f"Claimed warm sandbox {entry.container_name} for {user_id}"
                    )

                    # 异步持久化到 MongoDB
                    self._store_mapping(entry)

                    # 补充预热池
                    threading.Thread(
                        target=self.ensure_warm_pool,
                        daemon=True,
                    ).start()

                    return entry.sandbox

        return None

    @measured("sandbox.create")
    def _create_for_user(self, user_id: str) -> CustomOpenSandbox:
        """为用户创建新容器"""
        # 正常 Web 链路由 AgentLoader 串行创建；这里仍做二次检查，防止其他调用方
        # 并发进入 Manager 时各自创建并覆盖同一 user_id 的映射。
        with self._lock:
            current_name = self._user_map.get(user_id)
            current = self._entries.get(current_name) if current_name else None
            if current is not None and current.is_healthy():
                current.touch()
                return current.sandbox

        safe_user_id = "".join(c if c.isalnum() else "_" for c in user_id)
        name = f"erp-sandbox-{safe_user_id}-{uuid.uuid4().hex[:12]}"

        config = SandboxConfig(name=name)
        sandbox = create_secure_sandbox(config)
        sandbox.execute(
            "mkdir -p /workspace /workspace/data /workspace/analysis "
            "/workspace/output /skills"
        )

        entry = SandboxEntry(
            sandbox=sandbox,
            user_id=user_id,
            state=SandboxState.CLAIMED,
        )
        entry.claimed_at = datetime.now()

        raced_entry = None
        with self._lock:
            current_name = self._user_map.get(user_id)
            current = self._entries.get(current_name) if current_name else None
            if current is not None and current.is_healthy():
                current.touch()
                raced_entry = current
            else:
                self._entries[name] = entry
                self._user_map[user_id] = name

        if raced_entry is not None:
            # 有并发调用已经抢先成功，锁外清理自己刚创建的多余容器。
            try:
                sandbox.destroy_container()
            except Exception:
                pass
            return raced_entry.sandbox

        self._store_mapping(entry)
        sandbox_logger.info(f"New sandbox created for {user_id}: {name}")
        return sandbox

    # ============================================================
    # MongoDB 缓存（持久化 user→container 映射）
    # ============================================================

    def _store_mapping(self, entry: SandboxEntry):
        """写入 user→container 映射，并声明本实例持有租约。"""
        cache = _cache()
        if cache is None:
            return
        try:
            cache.update_one(
                {"user_id": entry.user_id},
                {
                    "$set": {
                        **entry.to_dict(),
                        "owner": INSTANCE_ID,
                        "lease_until": _lease_deadline(),
                    }
                },
                upsert=True,
            )
            entry.state = SandboxState.CACHED
        except Exception as e:
            sandbox_logger.warning(f"Failed to persist sandbox cache: {e}")

    def _load_mapping(self, user_id: str) -> str | None:
        cache = _cache()
        if cache is None:
            return None
        try:
            doc = cache.find_one({"user_id": user_id})
            return (doc or {}).get("container_name") or None
        except Exception as e:
            sandbox_logger.warning(f"Failed to read sandbox cache: {e}")
            return None

    def _drop_mapping(self, user_id: str):
        cache = _cache()
        if cache is None:
            return
        try:
            cache.delete_one({"user_id": user_id})
        except Exception as e:
            sandbox_logger.warning(f"Failed to cleanup sandbox cache: {e}")

    def _attach_cached(self, user_id: str) -> CustomOpenSandbox | None:
        """接手 Mongo 里记录的容器；容器已不在就丢掉映射。"""
        container_name = self._load_mapping(user_id)
        if not container_name:
            return None
        try:
            sandbox = CustomOpenSandbox(container_name=container_name)
            if not sandbox.ping():
                raise RuntimeError("container not running")
        except Exception as e:
            sandbox_logger.info(f"Cached sandbox {container_name} unusable: {e}")
            self._drop_mapping(user_id)
            return None

        entry = SandboxEntry(
            sandbox=sandbox, user_id=user_id, state=SandboxState.CACHED
        )
        entry.claimed_at = datetime.now()
        with self._lock:
            self._entries[container_name] = entry
            self._user_map[user_id] = container_name
        sandbox_logger.info(f"Restored sandbox from cache: {container_name}")
        return sandbox

    # ============================================================
    # 归属租约（多实例）
    # ============================================================

    def _claim_lease(self, user_id: str) -> bool:
        """抢归属：无文档 / 租约过期 / 本来就是本实例 → 成功。"""
        cache = _cache()
        if cache is None:
            return True
        now = datetime.now()
        try:
            cache.find_one_and_update(
                {
                    "user_id": user_id,
                    "$or": [
                        {"lease_until": {"$lt": now}},
                        {"lease_until": {"$exists": False}},
                        {"owner": INSTANCE_ID},
                    ],
                },
                {
                    "$set": {"owner": INSTANCE_ID, "lease_until": _lease_deadline()},
                    "$setOnInsert": {"created_at": now},
                },
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
            return True
        except DuplicateKeyError:
            return False

    def _claim_lease_or_wait(self, user_id: str) -> None:
        """抢不到就短暂等待；超时抛错，不和另一个实例并发写同一个 /workspace。"""
        deadline = time.monotonic() + LEASE_WAIT_SECONDS
        while not self._claim_lease(user_id):
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"sandbox for {user_id} is leased by another instance"
                )
            time.sleep(0.3)

    def _set_lease(self, user_id: str, until: datetime) -> None:
        cache = _cache()
        if cache is None:
            return
        try:
            cache.update_one(
                {"user_id": user_id, "owner": INSTANCE_ID},
                {"$set": {"lease_until": until}},
            )
        except Exception as e:
            sandbox_logger.warning(f"Failed to refresh sandbox lease: {e}")

    # ============================================================
    # 重建 / 销毁
    # ============================================================

    def rebuild(self, user_id: str = "default_user") -> CustomOpenSandbox:
        """重建用户沙箱（故障恢复）"""
        active_runs = 0
        with self._lock:
            container_name = self._user_map.get(user_id)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                active_runs = entry.active_runs
                self._remove_entry(entry)

        sandbox = self._create_for_user(user_id)
        if active_runs:
            with self._lock:
                replacement = self._entries.get(self._user_map.get(user_id, ""))
                if replacement is not None:
                    replacement.active_runs = active_runs
        return sandbox

    def destroy_user_sandbox(self, user_id: str):
        """销毁用户沙箱"""
        with self._lock:
            container_name = self._user_map.pop(user_id, None)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                self._remove_entry(entry)
                self._drop_mapping(user_id)
                sandbox_logger.info(f"Sandbox destroyed for user: {user_id}")

    def destroy_all(self):
        """销毁所有沙箱"""
        with self._lock:
            for entry in list(self._entries.values()):
                try:
                    entry.sandbox.destroy_container()
                except Exception:
                    pass
            self._entries.clear()
            self._user_map.clear()
        sandbox_logger.info("All sandboxes destroyed")

    # ============================================================
    # 超时回收
    # ============================================================

    def cleanup_idle_sandboxes(self):
        """回收超时的空闲沙箱"""
        now = datetime.now()
        with self._lock:
            for entry in list(self._entries.values()):
                if entry.state in (SandboxState.CLAIMED, SandboxState.CACHED):
                    if entry.active_runs > 0:
                        continue
                    idle_time = now - entry.last_active_at
                    if idle_time > self._idle_timeout:
                        sandbox_logger.info(
                            f"Reclaiming idle sandbox: {entry.container_name} "
                            f"(idle {idle_time.total_seconds() / 60:.0f}min)"
                        )
                        user_id = entry.user_id
                        self._remove_entry(entry)
                        if user_id:
                            self._user_map.pop(user_id, None)
                            self._drop_mapping(user_id)

    # ============================================================
    # 健康检查
    # ============================================================

    def get_active_container(self, user_id: str = "default_user") -> str | None:
        """获取用户当前活跃的容器ID（供健康检查中间件使用）"""
        with self._lock:
            container_name = self._user_map.get(user_id)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                if entry.is_healthy():
                    return entry.container_id
        return None

    def touch(self, user_id: str) -> None:
        """记录某个用户沙箱仍在被使用，供健康检查链路调用。"""
        with self._lock:
            container_name = self._user_map.get(user_id)
            entry = self._entries.get(container_name) if container_name else None
            if entry is not None:
                entry.touch()

    def acquire_lease(self, user_id: str) -> bool:
        """标记正在运行的 Agent 流：进程内计数 + 延长 Mongo 租约。"""
        with self._lock:
            container_name = self._user_map.get(user_id)
            entry = self._entries.get(container_name) if container_name else None
            if entry is None:
                return False
            entry.active_runs += 1
            entry.touch()
        self._set_lease(user_id, _lease_deadline())
        return True

    def release_lease(self, user_id: str) -> None:
        """释放运行租约；本实例不再持有活跃流时让出归属，别的实例可以立刻接手。"""
        with self._lock:
            container_name = self._user_map.get(user_id)
            entry = self._entries.get(container_name) if container_name else None
            if entry is not None:
                entry.active_runs = max(0, entry.active_runs - 1)
                entry.touch()
            idle = entry is None or entry.active_runs == 0
        if idle:
            self._set_lease(user_id, datetime.now())

    def health_check_all(self):
        """检查所有沙箱健康状态"""
        with self._lock:
            unhealthy = []
            for name, entry in self._entries.items():
                if not entry.is_healthy():
                    unhealthy.append(entry)

        # 在锁外重建故障容器
        for entry in unhealthy:
            sandbox_logger.warning(
                f"Unhealthy sandbox detected: {entry.container_name} "
                f"(user={entry.user_id})"
            )
            if entry.user_id:
                self.rebuild(entry.user_id)

    # ============================================================
    # 内部工具
    # ============================================================

    def _remove_entry(self, entry: SandboxEntry):
        """移除并销毁一个条目（必须在锁内调用）"""
        try:
            entry.sandbox.destroy_container()
        except Exception:
            pass
        entry.state = SandboxState.DESTROYED
        self._entries.pop(entry.container_name, None)
        if entry.user_id:
            self._user_map.pop(entry.user_id, None)


# ============================================================
# 全局单例
# ============================================================

sandbox_manager = SandboxManager()
