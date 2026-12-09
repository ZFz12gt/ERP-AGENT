"""
全局配置模块
LLM、Store、Checkpointer、沙箱连接参数
"""

from langchain_deepseek import ChatDeepSeek

from .env_utils import get_env, get_env_bool, get_env_int

# ============ LLM 配置 ============
LLM_MODEL = get_env("LLM_MODEL", "deepseek-chat")
LLM_BASE_URL = get_env("LLM_BASE_URL", "https://api.deepseek.com")
LLM_API_KEY = get_env("DEEPSEEK_API_KEY", "")
LLM_TEMPERATURE = 0.1
LLM_MAX_TOKENS = 4096
LLM_REASONING_EFFORT = get_env("LLM_REASONING_EFFORT", "high")
# 端点是否支持 thinking 扩展参数。官方 DeepSeek API 不认识 extra_body.thinking /
# reasoning_effort，接官方端点时置 false（不发送该字段）；自建 OpenAI 兼容端点
# 支持扩展思考时保持默认 true。
LLM_THINKING_SUPPORTED = get_env_bool("LLM_THINKING", True)


def get_llm(
    *,
    thinking: bool = True,
    timeout: float | None = None,
    max_retries: int = 2,
    max_tokens: int = LLM_MAX_TOKENS,
    model: str | None = None,
) -> ChatDeepSeek:
    """获取 DeepSeek 模型实例。

    主 Agent 使用思考模式；需要强制结构化输出的内部评审器使用
    非思考模式，避免 DeepSeek 拒绝 ``tool_choice`` 参数。

    Args:
        model: 覆盖默认模型名（来自 ``harness_config.yaml: review.model``）。
            只支持 DeepSeek 模型名；空值用 ``LLM_MODEL``。
    """
    common_kwargs = {
        "model": model or LLM_MODEL,
        "base_url": LLM_BASE_URL,
        "api_key": LLM_API_KEY,
        "max_tokens": max_tokens,
        "max_retries": max_retries,
    }
    if timeout is not None:
        common_kwargs["timeout"] = timeout
    if not LLM_THINKING_SUPPORTED:
        # 端点不支持 thinking 扩展字段：一个都不发，只靠模型自身能力。
        return ChatDeepSeek(**common_kwargs, temperature=LLM_TEMPERATURE)
    if thinking:
        return ChatDeepSeek(
            **common_kwargs,
            reasoning_effort=LLM_REASONING_EFFORT,
            extra_body={"thinking": {"type": "enabled"}},
        )
    return ChatDeepSeek(
        **common_kwargs,
        temperature=LLM_TEMPERATURE,
        extra_body={"thinking": {"type": "disabled"}},
    )


# ============ MongoDB 配置 ============
MONGODB_URI = get_env("MONGODB_URI") or "mongodb://localhost:27017"
MONGODB_DB_NAME = get_env("MONGODB_DB_NAME") or "erp_agent"

# ============ MCP Server 配置 ============
MCP_SERVER_URL = get_env("MCP_SERVER_URL", "http://localhost:9000")
MCP_SSE_URL = f"{MCP_SERVER_URL}/sse"

# ============ 沙箱配置 ============
SANDBOX_IMAGE = get_env(
    "SANDBOX_IMAGE", "python:3.11-slim"
)  # Docker 镜像名称，具体是 Python 3.11 的 slim（精简）版本
SANDBOX_WORK_DIR = "/workspace"
SANDBOX_SKILLS_DIR = "/skills"
SANDBOX_MEMORIES_DIR = "/memories"
SANDBOX_WARM_POOL_SIZE = get_env_int("SANDBOX_WARM_POOL_SIZE", 1)
SANDBOX_IDLE_TIMEOUT_MINUTES = get_env_int("SANDBOX_IDLE_TIMEOUT_MINUTES", 30)
SANDBOX_MAINTENANCE_INTERVAL_SECONDS = get_env_int(
    "SANDBOX_MAINTENANCE_INTERVAL_SECONDS", 60
)
SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS = get_env_int(
    "SANDBOX_HEALTH_CHECK_INTERVAL_SECONDS", 30
)
# 安全沙箱创建失败时是否允许降级成无防护容器。
# 默认 false（fail-closed）：宁可让本次沙箱不可用、走 LocalShell 回退，
# 也不要在用户不知情的情况下用裸容器执行代码。
SANDBOX_ALLOW_BASIC_FALLBACK = get_env_bool("SANDBOX_ALLOW_BASIC_FALLBACK", False)
# 沙箱内 pip 源。默认阿里云：国内直连 pypi.org 经常超时，而安装失败被
# `|| true` 吞掉后只会表现为 "ModuleNotFoundError"，很难定位。
SANDBOX_PIP_INDEX_URL = get_env("PIP_INDEX_URL") or "https://mirrors.aliyun.com/pypi/simple/"
# tmpfs 大小。matplotlib + numpy 解包后约 150MB，256m 的工作区装不下，
# pip 会以 [Errno 28] No space left on device 失败。
SANDBOX_WORKSPACE_SIZE = get_env("SANDBOX_WORKSPACE_SIZE", "1g")
SANDBOX_TMPFS_SIZE = get_env("SANDBOX_TMPFS_SIZE", "256m")

# ============ Agent 配置 ============
MAX_MODEL_CALLS = get_env_int("MAX_MODEL_CALLS", 50)
MAX_TOOL_CALLS = get_env_int("MAX_TOOL_CALLS", 30)
SUMMARIZATION_THRESHOLD = 0.85  # 85% 上下文窗口时触发摘要

# ============ 中断配置 ============
INTERRUPT_ON_TOOLS = {
    "order_create": {"allowed_decisions": ["approve", "reject"]},
    "order_update": {"allowed_decisions": ["approve", "reject"]},
    # 状态变更不可逆（例如已发货 → 已完成），必须人工确认。
    # 子Agent YAML 早已声明该工具需要审批，但主Agent 之前没拦截，
    # 主Agent 直接调用时等同绕过审批（见 loader.interrupt_coverage_gaps 的审计）。
    "order_update_status": {"allowed_decisions": ["approve", "reject"]},
}
