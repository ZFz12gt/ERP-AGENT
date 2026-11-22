"""
Harness 编排模块（真 Harness 架构核心）

职责：
1. HarnessPhaseState — 扩展 LangGraph 状态（phase / plan / review_result）
2. load_harness_config — 加载声明式 DSL 配置（harness_config.yaml）
3. build_rubric / detect_task_type — 按任务类型生成评审标准
4. HarnessPhaseMiddleware — 阶段状态机 + rubric 注入

设计说明：
- 阶段（phase）不再是 chat.py 里的正则猜测，而是 graph state 中的结构化字段，
  由中间件在钩子中写入，可被 checkpoint 持久化、可被 values 流读取。
- 评审（review）交给框架原生 RubricMiddleware：注入 rubric 后，
  其 grader 子Agent 会结构化产出 satisfied / needs_revision / failed 判定，
  needs_revision 时自动打回模型重做，形成真正的 Review 回路。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from typing_extensions import NotRequired, TypedDict

from langchain.agents.middleware import AgentMiddleware, Runtime
from langchain.agents.middleware.types import AgentState, PrivateStateAttr

from .schema import Phase, ReviewResult, Plan, PlanStep
from .log_utils import agent_logger

# DSL 配置文件路径
HARNESS_CONFIG_PATH = Path(__file__).parent / "harness_config.yaml"


class HarnessConfigError(ValueError):
    """DSL 配置结构非法（字段类型错、阶段缺失/乱序、枚举值越界）。

    由 ``_validate_config`` 抛出，``load_harness_config`` 捕获后降级到
    ``_DEFAULT_CONFIG``，保证配置文件写坏不会拖垮 Agent 启动；但日志会明确
    指出哪一行不合法，避免「配置写了但静默不生效」。
    """


# 阶段词表：yaml 中的 phases 必须与之一致（顺序即流转顺序）。
# thinking 不是 DSL 阶段，它是「流已开始但 before_agent 还没跑」的初始态，
# 由 chat.py 在前端展示，因此不在 phases 列表里。
PHASE_ORDER: tuple[Phase, ...] = (
    Phase.planning,
    Phase.executing,
    Phase.reviewing,
    Phase.result,
)

# 允许的阶段迁移表。
#
# 注意：``HarnessPhaseState`` 是 TypedDict，LangGraph 在运行时不校验注解，
# 所以「声明为 Phase」只提供静态类型价值；真正的守卫是 ``_transition()``，
# 它在这里查表并拒绝非法写入。
ALLOWED_TRANSITIONS: dict[Phase | None, frozenset[Phase]] = {
    None: frozenset({Phase.planning}),          # 新会话首轮
    Phase.thinking: frozenset({Phase.planning}),  # 仅流刚开始
    Phase.planning: frozenset({Phase.executing, Phase.reviewing, Phase.result}),
    Phase.executing: frozenset({Phase.executing, Phase.reviewing, Phase.result}),
    Phase.reviewing: frozenset({Phase.reviewing, Phase.executing, Phase.result}),
    Phase.result: frozenset({Phase.planning, Phase.result}),  # 新一轮对话回到 planning
}

_VALID_VERDICTS = frozenset(
    {"satisfied", "needs_revision", "failed", "max_iterations_reached", "grader_error"}
)

# state 里实际存的阶段值。用 Literal 而不是 Phase：写入时统一取 ``Phase.value``，
# 保证 json / checkpoint 里永远是纯 str，避免 Enum 在跨进程序列化后类型漂移。
PhaseName = Literal["thinking", "planning", "executing", "reviewing", "result"]


def coerce_phase(value: Any) -> Phase | None:
    """把 state 里读到的任意值归一成 ``Phase``；无法识别返回 None。

    checkpoint 反序列化后 ``Phase`` 成员会退化成纯 ``str``，因此每次读
    state 都要过一遍这里，不能直接 ``isinstance`` 判断。
    """
    if value is None:
        return None
    if isinstance(value, Phase):
        return value
    try:
        return Phase(str(value))
    except ValueError:
        return None


def _transition(current: Any, target: Phase) -> Phase | None:
    """校验并返回目标阶段；非法迁移返回 None（调用方不写 phase）。

    选择「拒绝写入 + 记 warning」而不是抛异常：状态机自身的 bug 不应该
    打断用户对话。非法次数可通过 ``phase`` 停留在旧值而被观测到。
    """
    cur = coerce_phase(current)
    if cur is target:
        return target
    allowed = ALLOWED_TRANSITIONS.get(cur)
    if allowed and target in allowed:
        return target
    agent_logger.warning(
        f"Rejected illegal harness phase transition: {cur} -> {target.value}"
    )
    return None


def phase_labels(config: dict[str, Any] | None = None) -> dict[str, str]:
    """从 DSL 生成 阶段名 → 前端展示文案 的映射。

    这是 ``harness_config.yaml: phases`` 的唯一消费者。此前 chat.py 另有一份
    硬编码 ``PHASE_LABELS``，导致「改 YAML 不改代码」实际不成立。
    """
    cfg = config if config is not None else load_harness_config()
    labels: dict[str, str] = {Phase.thinking.value: "💭 思考中"}
    for item in cfg.get("phases", []) or []:
        if isinstance(item, dict) and item.get("name") and item.get("label"):
            labels[str(item["name"])] = str(item["label"])
    return labels


# 后端 todo status → 前端词表。
# 框架 TodoListMiddleware 写 ``completed``，前端 ``types.ts`` 只认 ``complete``；
# 不做归一会让进度条永远算成 0/N。放在 harness 层而不是 chat 层，是为了
# 不依赖 FastAPI/Mongo 依赖链就能单测这条契约。
TODO_STATUS_TO_FRONTEND = {
    "pending": "pending",
    "in_progress": "in_progress",
    "completed": "complete",
    "complete": "complete",
    "cancelled": "cancelled",
}


def normalize_todos(todos: list | None) -> list[dict[str, str]]:
    """把框架 todo 列表投影成前端可消费的结构（含 status 归一）。"""
    items: list[dict[str, str]] = []
    for i, todo in enumerate(todos or []):
        if not isinstance(todo, dict):
            continue
        raw_status = str(todo.get("status", "pending"))
        items.append(
            {
                "id": str(todo.get("id") or f"todo-{i}"),
                "content": str(todo.get("content", "")),
                "status": TODO_STATUS_TO_FRONTEND.get(raw_status, "pending"),
            }
        )
    return items


class HarnessPhaseState(AgentState):
    """Harness 扩展状态：在 DeepAgentState 基础上增加阶段/计划/评审字段。

    通过 HarnessPhaseMiddleware.state_schema 声明，由框架自动合并进 graph state，
    因此这些字段会出现在 checkpoint 和 values 流中（可观测、可恢复）。
    """

    phase: NotRequired[PhaseName]
    """当前阶段。实际写入前由 ``_transition`` 守卫，非法迁移被拒绝并记 warning。"""

    plan: NotRequired[dict]
    """结构化任务规划（schema.Plan 序列化后的 dict）"""

    review_result: NotRequired[dict]
    """评审结果（schema.ReviewResult 序列化后的 dict）"""

    _harness_rubric_source: NotRequired[Annotated[str, PrivateStateAttr]]
    """记录 rubric 是否由本中间件自动注入，用于跨 checkpoint 清理旧 rubric。"""

    review_decision: NotRequired[dict]
    _review_start: NotRequired[Annotated[int, PrivateStateAttr]]
    _review_write_attempted: NotRequired[Annotated[bool, PrivateStateAttr]]
    _review_signals: NotRequired[Annotated[list[str], PrivateStateAttr]]


# 配置缺失时的兜底（避免文件缺失导致整个 Agent 启动失败）
_DEFAULT_CONFIG: dict[str, Any] = {
    "phases": [
        {"name": "planning", "label": "📝 规划中"},
        {"name": "executing", "label": "⚙️ 执行中"},
        {"name": "reviewing", "label": "🔍 审查中"},
        {"name": "result", "label": "📊 已完成"},
    ],
    "review": {"max_iterations": 3, "model": None},
    "task_types": {},
    "rubrics": {"default": "1. 完整回答用户问题，未遗漏关键信息\n2. 数据来自真实工具调用\n3. 输出格式规范"},
    "observability": {"trace_phase_transitions": True},
}


def _validate_config(raw: Any) -> dict[str, Any]:
    """校验 DSL 结构，非法直接抛 ``HarnessConfigError``。

    校验项都是「写错会导致静默失效」的地方：
    - ``phases`` 缺失 / 名字与顺序不是 planning → executing → reviewing → result
    - ``review.max_iterations`` 不是正整数
    - ``rubrics`` / ``task_types`` 不是映射，或 rubric 不是字符串
    - ``task_types[*].keywords`` 不是字符串列表
    """
    if not isinstance(raw, dict):
        raise HarnessConfigError(f"config root must be a mapping, got {type(raw).__name__}")

    phases = raw.get("phases")
    if not isinstance(phases, list) or not phases:
        raise HarnessConfigError("'phases' must be a non-empty list")
    if not all(isinstance(item, dict) and item.get("label") for item in phases):
        raise HarnessConfigError("every phases[i] must be a mapping with a 'label'")
    # 名字与顺序一起校验：缺、重、乱序、拼错都会在这里失败。
    expected = [p.value for p in PHASE_ORDER]
    names = [str(item.get("name") or "") for item in phases]
    if names != expected:
        raise HarnessConfigError(
            f"phases must be exactly {expected} in that order (flow order is significant), got {names}"
        )

    review = raw.get("review") or {}
    if not isinstance(review, dict):
        raise HarnessConfigError("'review' must be a mapping")
    if "max_iterations" in review:
        iterations = review["max_iterations"]
        if not isinstance(iterations, int) or isinstance(iterations, bool) or iterations < 1:
            raise HarnessConfigError(
                f"review.max_iterations must be a positive int, got {iterations!r}"
            )

    rubrics = raw.get("rubrics") or {}
    if not isinstance(rubrics, dict):
        raise HarnessConfigError("'rubrics' must be a mapping")
    for key, value in rubrics.items():
        if not isinstance(value, str):
            raise HarnessConfigError(f"rubrics.{key} must be a string")
    if not rubrics.get("default"):
        raise HarnessConfigError("'rubrics.default' is required as the fallback standard")

    task_types = raw.get("task_types") or {}
    if not isinstance(task_types, dict):
        raise HarnessConfigError("'task_types' must be a mapping")
    for key, spec in task_types.items():
        if not isinstance(spec, dict):
            raise HarnessConfigError(f"task_types.{key} must be a mapping")
        keywords = spec.get("keywords", [])
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords):
            raise HarnessConfigError(f"task_types.{key}.keywords must be a list of strings")

    observability = raw.get("observability") or {}
    if not isinstance(observability, dict):
        raise HarnessConfigError("'observability' must be a mapping")
    if "trace_phase_transitions" in observability and not isinstance(
        observability["trace_phase_transitions"], bool
    ):
        raise HarnessConfigError("observability.trace_phase_transitions must be a bool")

    return raw


def load_harness_config(config_path: Path | None = None) -> dict[str, Any]:
    """加载 Harness DSL 配置。

    Args:
        config_path: 配置文件路径，默认使用模块目录下的 harness_config.yaml。

    Returns:
        配置字典。文件缺失或解析失败时回退到 _DEFAULT_CONFIG（保证降级可用）。
    """
    path = config_path or HARNESS_CONFIG_PATH
    if not path.exists():
        agent_logger.warning(f"Harness config not found at {path}, using defaults")
        return _DEFAULT_CONFIG

    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except Exception as e:
        agent_logger.error(f"Failed to read harness config {path}: {e}, using defaults")
        return _DEFAULT_CONFIG

    try:
        return _validate_config(raw)
    except HarnessConfigError as e:
        # 配置写坏时降级运行，但必须吵：静默降级等于让人以为改 YAML 生效了。
        agent_logger.error(
            f"Invalid harness config at {path}: {e} -- falling back to built-in defaults"
        )
        return _DEFAULT_CONFIG


def detect_task_type(messages: list[Any], config: dict[str, Any]) -> str:
    """根据用户消息识别任务类型，用于选择对应的评审标准。

    规则：取最近一条 HumanMessage 的文本，按 task_types 的关键词命中判定。
    多个类型命中时取关键词命中数量最多者；无命中返回 "default"。
    """
    task_types = config.get("task_types", {})
    if not task_types:
        return "default"

    # 收集用户消息文本（取最近的人类消息）
    user_text = ""
    for msg in reversed(messages or []):
        if getattr(msg, "type", "") == "human":
            user_text = str(getattr(msg, "content", "") or "")
            break

    if not user_text:
        return "default"

    best_type, best_score = "default", 0
    for task_type, spec in task_types.items():
        keywords = spec.get("keywords", []) if isinstance(spec, dict) else []
        score = sum(1 for kw in keywords if kw in user_text)
        if score > best_score:
            best_type, best_score = task_type, score

    return best_type


# 这些词意味着请求通常需要工具调用、业务数据核验或多步执行，适合进入
# grader。它们是确定性的本地规则，不会为了判断“是否审查”再额外调用一次模型。
_DEFAULT_REVIEW_TRIGGER_KEYWORDS = (
    "查询", "搜索", "获取", "列出", "统计", "分析", "对比", "比较", "评估",
    "报表", "报告", "图表", "下单", "采购", "订单", "审批", "创建", "修改", "删除",
    "库存", "入库", "出库", "盘点", "预警", "供应商", "供货", "价格", "报价",
    "生成", "导出", "下载", "上传", "安装", "配置", "执行", "调用", "脚本", "代码",
    "文件", "批量", "验证", "检查", "审查", "复核", "评审", "验收", "完整", "详细", "请帮我做",
)

_DEFAULT_TRIVIAL_PATTERNS = (
    re.compile(
        r"^(?:你好|您好|嗨|哈喽|hello|hi|hey|早上好|晚上好|晚安|谢谢|感谢|多谢|"
        r"在吗|你是谁|再见|拜拜|好的|好哒|收到|明白|了解|ok|okay|行|嗯|嗯嗯)"
        r"[!！。,.，、\s~～]*$",
        re.IGNORECASE,
    ),
)

_DEFINITION_PATTERN = re.compile(
    r"^(?:什么是|什么叫|何为|如何理解|请解释|解释一下).*"
    r"[？?。.!！\s]*$|.*(?:是什么|什么意思|含义|定义)[？?。.!！\s]*$",
    re.IGNORECASE,
)


def latest_human_text(messages: list[Any] | None) -> str:
    """提取当前请求最近一条人类消息的纯文本内容。"""
    for msg in reversed(messages or []):
        if getattr(msg, "type", "") != "human":
            continue
        content = getattr(msg, "content", "") or ""
        if isinstance(content, list):
            # 多模态消息只取文本块；图片本身不应让简单请求触发 grader。
            content = " ".join(
                str(block.get("text", ""))
                for block in content
                if isinstance(block, dict) and block.get("type") == "text"
            )
        return re.sub(r"\s+", " ", str(content)).strip()
    return ""


def should_use_grader(messages: list[Any] | None, config: dict[str, Any]) -> bool:
    """判断本次请求是否需要调用 grader。

    ``review.mode`` 支持三种模式：

    * ``auto``（默认）：问候/感谢等短对话放行，业务查询和多步任务审查；
    * ``always``：兼容旧行为，每次有用户输入都审查；
    * ``never``：临时关闭审查。

    自动模式只做本地字符串判断，避免为了省 grader 调用而新增一次 LLM 调用。
    """
    review_config = config.get("review", {}) if isinstance(config, dict) else {}
    review_config = review_config if isinstance(review_config, dict) else {}
    mode = str(review_config.get("mode", "auto")).strip().lower()
    text = latest_human_text(messages)

    if mode == "never":
        return False
    if mode == "always":
        return bool(text)
    if not text:
        return False

    for pattern in _DEFAULT_TRIVIAL_PATTERNS:
        if pattern.fullmatch(text):
            return False

    # 纯概念解释不需要访问 ERP 数据，也不必为它额外启动 grader；带有
    # “查询/分析/生成”等动作的长请求仍会在下面的触发规则中进入审查。
    if re.fullmatch(r"(?:什么是[\w]{1,12}|[\w]{1,12}是什么)[？?。\s]*", text):
        return False

    configured_keywords = review_config.get("trigger_keywords")
    if isinstance(configured_keywords, list):
        trigger_keywords = tuple(str(item) for item in configured_keywords if item)
    else:
        trigger_keywords = _DEFAULT_REVIEW_TRIGGER_KEYWORDS

    # 任务类型关键词（analysis/order/inventory/supplier）也属于强触发条件。
    if detect_task_type(messages or [], config) != "default":
        return True
    if any(keyword in text for keyword in trigger_keywords):
        return True

    # 没有明确业务动作但内容较长时，通常是多约束、多步骤请求，进入审查。
    try:
        min_length = int(review_config.get("min_length", 50))
    except (TypeError, ValueError):
        min_length = 50
    return len(text) >= max(1, min_length)


def build_rubric(task_type: str, config: dict[str, Any]) -> str:
    """按任务类型生成评审标准（rubric）字符串。

    RubricMiddleware 收到该字符串后，会由 grader 子Agent 逐条对照
    执行记录（transcript）打分，驱动"是否重做"的判定。
    """
    rubrics = config.get("rubrics", {})
    rubric = rubrics.get(task_type) or rubrics.get("default", "")
    return rubric.strip()


def _build_plan_from_todos(todos: list | None) -> dict | None:
    """将 TodoListMiddleware 的 todos 转换为结构化 Plan（让 Plan/PlanStep 模型真正生效）。

    todos 格式（框架产出）: [{content: str, status: "pending"|"in_progress"|"completed"}]
    Plan 格式（Harness 结构化）: {steps: [{id, content, status, result}], created_at, current_step}

    Returns:
        Plan.model_dump() 或 None（todos 为空时）
    """
    if not todos:
        return None

    steps: list[PlanStep] = []
    current_step: str | None = None
    for i, t in enumerate(todos):
        if not isinstance(t, dict):
            continue
        content = t.get("content", "")
        status = t.get("status", "pending")
        if status not in {"pending", "in_progress", "completed"}:
            # 框架或其他中间件可能写入脏状态；归一而不是让 ValidationError
            # 打断整轮对话（after_model / after_agent 都会被它炸掉）。
            agent_logger.warning(f"Unknown todo status {status!r}, coercing to 'pending'")
            status = "pending"
        step_id = f"step-{i}"
        steps.append(PlanStep(id=step_id, content=content, status=status))
        if status == "in_progress" and current_step is None:
            current_step = step_id

    return Plan(steps=steps, current_step=current_step).model_dump()


class HarnessPhaseMiddleware(AgentMiddleware):
    """Harness 阶段状态机中间件。

    职责：
    - before_agent: 按需识别请求 → 仅对业务/多步任务注入 rubric → 置 phase=planning
    - after_agent:  置 phase=result（终态）

    阶段字段写入 state，供 chat.py 从 values 流读取并向前端发射结构化 SSE 事件，
    替代原先对 LLM 输出文本的正则猜测。
    """

    state_schema = HarnessPhaseState

    def __init__(self, config_path: Path | None = None, router_model=None):
        self._config = load_harness_config(config_path)
        from .review_policy import ReviewPolicy
        self._review_policy = ReviewPolicy(self._config, router_model)
        self.tools = []

    @property
    def name(self) -> str:
        return "HarnessPhaseMiddleware"

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """执行前：按需注入 rubric + 置初始阶段为 planning。

        ``RubricMiddleware`` 本身是 state-driven 的：只有 state 中存在 rubric
        才会调用 grader。这里不再无条件注入 default rubric，因此“你好”等
        简单请求不会产生额外的审查模型调用。
        """
        return self._begin(state, self._review_policy.start(state))

    async def abefore_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        return self._begin(state, await self._review_policy.astart(state))

    def _begin(self, state: Any, policy_update: dict[str, Any]) -> dict[str, Any]:
        """合并「进入 planning」与路由结果，阶段写入前先过转移守卫。"""
        update: dict[str, Any] = dict(policy_update)
        target = _transition(state.get("phase"), Phase.planning)
        if target is not None:
            update["phase"] = target.value
        return update

    def after_model(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """模型返回后：跟踪阶段 + 同步结构化 plan。

        - 模型产出工具调用 → 置 phase=executing（结构性写入，非正则猜测）
        - 将 TodoListMiddleware 的 todos 同步为结构化 Plan 写入 plan 字段
        """
        updates: dict[str, Any] = {}

        messages = state.get("messages", [])
        # 只最后一条：after_model 拿到的就是刚产出的 AIMessage。
        # 扫整轮会把「本轮曾经调过工具」误当成现在在调工具，评审打回后的
        # 纯文字重写会被错报成 executing。
        if messages and getattr(messages[-1], "tool_calls", None):
            target = _transition(state.get("phase"), Phase.executing)
            if target is not None:
                updates["phase"] = target.value

        # 同步 todos → plan（让 plan 字段真正生效）
        todos = state.get("todos")
        if todos:
            plan = _build_plan_from_todos(todos)
            if plan:
                updates["plan"] = plan

        return updates or None

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        """执行后：根据评审状态置终态阶段 + 构建结构化评审结果。

        说明：after_agent 钩子按逆序执行，RubricMiddleware（注册在本中间件之后）
        会先完成 grading 并更新 _rubric_status，故此处可读取其私有状态。
        """
        updates: dict[str, Any] = {}

        # 从 RubricMiddleware 的私有状态构建结构化评审结果（持久化到 checkpoint）
        # 只在本次 state 仍有 rubric 时读取 status。简单请求会清空自动 rubric，
        # 不能把上一个复杂请求的终态 review_result 误带到本次响应。
        status = state.get("_rubric_status") if state.get("rubric") else None
        if status and status not in _VALID_VERDICTS:
            # RubricMiddleware 的私有状态，跨版本可能换取值；宁可标成
            # grader_error 也不能让 ReviewResult 的 Literal 把整轮对话炸掉。
            agent_logger.warning(f"Unknown rubric verdict {status!r}, mapping to 'grader_error'")
            status = "grader_error"
        if status:
            evaluations = state.get("_rubric_evaluations") or []
            last = evaluations[-1] if evaluations else {}
            review_result = ReviewResult(
                verdict=status,
                explanation=last.get("explanation", ""),
                criteria=[dict(c) for c in last.get("criteria", [])],
                iteration=last.get("iteration", 0),
            )
            updates["review_result"] = review_result.model_dump()

        # 最终同步 plan（含评审后的最终步骤状态）
        todos = state.get("todos")
        if todos:
            plan = _build_plan_from_todos(todos)
            if plan:
                updates["plan"] = plan

        # 阶段流转：needs_revision 表示评审未通过、将打回重做 → reviewing；
        # 其余（satisfied/failed/超限/异常/无 rubric）均为终态 → result
        target = Phase.reviewing if status == "needs_revision" else Phase.result
        guarded = _transition(state.get("phase"), target)
        if guarded is not None:
            updates["phase"] = guarded.value

        return updates
