"""
沙箱创建 + 安全防护

Harness 核心思想：
1. 文件系统只读 (--read-only) + tmpfs 可写区域
2. 内存/CPU 资源限制
3. 网络隔离 (--network none 或受限网络)
4. Linux Capability 全部移除
5. seccomp 系统调用白名单
6. Python 依赖装到可写的 /workspace/python-packages

沙箱由 SandboxManager 统一管理，不直接暴露给 Agent。
"""
import docker
from pathlib import Path
from dataclasses import dataclass, field

from .custom_opensandbox import CustomOpenSandbox
from ..log_utils import sandbox_logger
from ..config import SANDBOX_WORK_DIR, SANDBOX_IMAGE, SANDBOX_ALLOW_BASIC_FALLBACK
from ..config import SANDBOX_PIP_INDEX_URL
from ..config import SANDBOX_TMPFS_SIZE, SANDBOX_WORKSPACE_SIZE


# ============================================================
# 沙箱配置数据类
# ============================================================

@dataclass
class SandboxConfig:
    """沙箱创建配置（可扩展）"""

    # --- 基础 ---
    image: str = SANDBOX_IMAGE
    name: str = "erp-sandbox"
    work_dir: str = SANDBOX_WORK_DIR

    # --- 安全防护 ---
    read_only: bool = True
    memory_limit: str = "512m"
    cpu_limit: float = 1.0
    network_mode: str = "bridge"          # "none" = 完全隔离, "bridge" = 受限
    tmpfs_size: str = SANDBOX_TMPFS_SIZE
    drop_all_caps: bool = True
    use_seccomp: bool = True
    seccomp_path: str = ""                # 空则使用内置 seccomp.json

    # --- 环境变量注入 ---
    env_vars: dict[str, str] = field(default_factory=dict)


# ============================================================
# 内置 seccomp 路径
# ============================================================

_BUILTIN_SECCOMP = str(Path(__file__).parent / "seccomp.json")


def _seccomp_security_opt(profile: str) -> str:
    """把 seccomp profile 内容内联给 daemon。

    不能传宿主文件路径：Docker Desktop（Windows/macOS）的 daemon 跑在 WSL2 /
    Linux VM 里，看不到 ``D:\\...`` 这种宿主路径，会把路径当 JSON 解析并报
    ``Decoding seccomp profile failed``。Engine 24+ 支持 ``seccomp=<json>``
    内联写法，因此这里直接传内容，Linux 与 Docker Desktop 通用。
    """
    return f"seccomp={profile.strip()}"


def _remove_container(client: "docker.DockerClient", name: str) -> None:
    """尽力清理半创建/残留容器，不掩盖真正的异常。"""
    try:
        existing = client.containers.get(name)
        existing.stop(timeout=3)
        existing.remove(force=True)
    except Exception:
        pass


# ============================================================
# 安全沙箱创建（Docker SDK）
# ============================================================

def create_secure_sandbox(config: SandboxConfig | None = None) -> CustomOpenSandbox:
    """
    创建安全加固的 Docker 沙箱容器

    七层安全防护：
    1. --read-only           文件系统只读
    2. --tmpfs /tmp          可写区域限制大小
    3. --memory / --cpus     资源上限
    4. --network none        网络隔离（或受限）
    5. --cap-drop ALL        移除所有 Linux Capability
    6. --security-opt seccomp  系统调用白名单
    7. --pids-limit          进程数上限

    Returns:
        CustomOpenSandbox 实例（已连接到新建容器）
    """
    if config is None:
        config = SandboxConfig()

    seccomp_path = config.seccomp_path or _BUILTIN_SECCOMP
    seccomp_profile = None
    if config.use_seccomp:
        if Path(seccomp_path).exists():
            with open(seccomp_path, "r", encoding="utf-8") as f:
                seccomp_profile = f.read()
        else:
            # 不回退到“无 seccomp 但其他照旧”的静默变弱：与 fail-closed 语义保持一致。
            message = f"seccomp profile not found: {seccomp_path}"
            if not SANDBOX_ALLOW_BASIC_FALLBACK:
                raise RuntimeError(
                    f"{message}；已拒绝在没有 seccomp 的情况下创建沙箱。"
                    "可设置 SANDBOX_ALLOW_BASIC_FALLBACK=true 显式降级。"
                )
            sandbox_logger.warning(
                f"{message}, seccomp disabled (SANDBOX_ALLOW_BASIC_FALLBACK=true)"
            )

    client = docker.from_env()

    # 检查容器是否已存在，存在则先移除
    try:
        existing = client.containers.get(config.name)
        sandbox_logger.info(f"Removing existing container: {config.name}")
        existing.stop(timeout=3)
        existing.remove(force=True)
    except docker.errors.NotFound:
        pass

    # 构建安全参数
    host_config_kwargs = {
        "read_only": config.read_only,
        "mem_limit": config.memory_limit,
        "nano_cpus": int(config.cpu_limit * 1e9),
        "pids_limit": 256,
        "tmpfs": {
            "/tmp": f"rw,noexec,nosuid,size={config.tmpfs_size}",
            # /workspace 必须显式写 exec：docker 给 --tmpfs 默认加 nodev,noexec，
            # 而 pip 装到工作区的 .so 需要 mmap(PROT_EXEC)，否则 numpy 报
            # failed to map segment from shared object。
            "/workspace": f"rw,nosuid,exec,size={SANDBOX_WORKSPACE_SIZE}",
            # ``--read-only`` 会让根目录下的 /skills 不可写；Skills 同步、
            # 用户 Skills 恢复都必须在独立的可写挂载点完成。
            "/skills": "rw,nosuid,nodev,size=128m",
        },
    }

    # 网络模式
    if config.network_mode == "none":
        host_config_kwargs["network_mode"] = "none"
    else:
        host_config_kwargs["network_mode"] = config.network_mode

    # Capability 安全
    if config.drop_all_caps:
        host_config_kwargs["cap_drop"] = ["ALL"]
        # 仅添加运行必需的最小 Capability
        host_config_kwargs["cap_add"] = ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"]

    # seccomp 安全策略
    security_opts = []
    if seccomp_profile:
        security_opts.append(_seccomp_security_opt(seccomp_profile))
    security_opts.append("no-new-privileges:true")
    host_config_kwargs["security_opt"] = security_opts

    # 环境变量
    environment = {
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        # 根文件系统保持只读时，第三方依赖安装到工作区而非 /usr/local。
        "PIP_TARGET": "/workspace/python-packages",
        "PYTHONPATH": "/workspace/python-packages",
        "PIP_INDEX_URL": SANDBOX_PIP_INDEX_URL,
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
    }
    environment.update(config.env_vars)

    try:
        sandbox_logger.info(
            f"Creating secure sandbox: {config.name} "
            f"(image={config.image}, memory={config.memory_limit}, "
            f"cpu={config.cpu_limit}, network={config.network_mode})"
        )

        container = client.containers.run(
            image=config.image,
            name=config.name,
            command="sleep infinity",
            detach=True,
            working_dir=config.work_dir,
            environment=environment,
            **host_config_kwargs,
        )

        sandbox_logger.info(
            f"Secure sandbox created: {config.name} ({container.id[:12]})"
        )

    except Exception as e:
        # 安全创建失败时默认 fail-closed：宁可本次没有沙箱，也不静默退化成
        # 无只读/无资源限制/无 cap-drop 的裸容器。显式设
        # SANDBOX_ALLOW_BASIC_FALLBACK=true 才允许旧行为。
        _remove_container(client, config.name)
        if not SANDBOX_ALLOW_BASIC_FALLBACK:
            client.close()
            raise RuntimeError(
                "安全沙箱创建失败，已拒绝降级为无防护容器。"
                f"原因：{e}。请检查 seccomp/profile、Docker 版本；"
                "确实需要旧行为时显式设置 SANDBOX_ALLOW_BASIC_FALLBACK=true"
            ) from e

        sandbox_logger.warning(
            f"Secure sandbox creation failed ({e}), falling back to basic mode "
            "(SANDBOX_ALLOW_BASIC_FALLBACK=true)"
        )

        container = client.containers.run(
            image=config.image,
            name=config.name,
            command="sleep infinity",
            detach=True,
            working_dir=config.work_dir,
            environment=environment,
        )
        sandbox_logger.info(
            f"Basic sandbox created (fallback): {config.name} ({container.id[:12]})"
        )

    client.close()

    # 创建 CustomOpenSandbox 实例连接到新容器
    sandbox = CustomOpenSandbox(container_name=config.name)

    return sandbox


