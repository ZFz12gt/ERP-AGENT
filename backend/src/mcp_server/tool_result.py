"""
MCP 工具统一返回信封（Envelope）+ 异常分层 + 输出预算。

设计约束（改这里之前先读完）：
1. 只有装饰器一处产出结构，23 个工具只写业务逻辑，不再各自 json.dumps；
2. 空字段不序列化（exclude_none），紧凑 JSON（无 indent）——缩进换行会白烧 30%~40% token；
3. 错误分三层：param（模型能自己改）/ business（ERP 明确拒绝）/ system（传输或内部异常），
   字段 error_type + hint 是模型唯一的决策入口，message 只讲事实；
4. 输出预算按 token 估算而非字符（中文 ≈ 1.5 token/字），超预算先压成分页摘要，
   再逐层截断，任何一层都不破坏 JSON 结构；
5. duration_ms 只进日志，不进返回体——模型不会用它做任何决策。
"""

from __future__ import annotations

import json
import logging
import re
import time
from functools import wraps
from inspect import signature
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel

from .server_config import (
    MAX_PAGE_SIZE,
    MCP_RESULT_DUMP_DIR,
    MCP_RESULT_MAX_CHARS,
    MCP_RESULT_MAX_TOKENS,
)

logger = logging.getLogger("erp.mcp.tools")

ErrorType = Literal["param", "business", "system"]

__all__ = [
    "ToolResult",
    "ParamError",
    "erp_tool",
    "classify",
    "ensure",
    "require_text",
    "check_page",
    "check_enum",
    "parse_json_arg",
    "serialize",
    "estimate_tokens",
]

_JSON_HINT = '传 JSON 对象字符串，例如 {"orderNumber":"PO20260101001","orderDetail":[{"partId":1,"quantity":100,"unitPrice":25.5}]}'
_TRUNCATE_HINT = "结果已截断：用对应的 *_page 翻页或缩小查询条件取剩余数据，不要假设已看到全部"
_RETRY_HINT = "后端不可用或超时，可重试一次；仍失败请告知用户，不要反复重试"
_MESSAGE_LIMIT = 300
_STRING_CLIP = 800  # 单条超长字符串（如 description）的裁剪长度


# --------------------------------------------------------------------------
# 信封
# --------------------------------------------------------------------------
class ToolResult(BaseModel):
    """所有 MCP 工具的唯一返回结构。空字段不序列化。"""

    ok: bool
    code: int = 0
    error_type: ErrorType | None = None
    message: str | None = None
    hint: str | None = None
    data: Any = None
    meta: dict[str, Any] | None = None
    artifacts: list[dict[str, Any]] | None = None


def serialize(result: ToolResult) -> str:
    """紧凑 JSON，去掉所有空字段。"""
    return result.model_dump_json(exclude_none=True)


# --------------------------------------------------------------------------
# 异常分层
# --------------------------------------------------------------------------
class ParamError(ValueError):
    """参数/协议层错误：调用方（模型）自己就能修好，不需要重试网络。"""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


# HTTP/业务码 → (错误类型, 给模型的下一步建议)
_CODE_RULES: dict[int, tuple[ErrorType, str]] = {
    400: ("param", "后端校验未通过：按 message 指出的字段修改后重试，不要原样重发同一请求"),
    401: ("system", "鉴权失败，重试无效：请告知用户检查 ERP 账号或 Token"),
    403: ("system", "无权限，重试无效：请告知用户当前账号缺少该操作权限"),
    404: ("business", "记录不存在：id 大概率错了，先用 *_page / *_search 查到真实 id，不要猜"),
    405: ("system", "该接口不支持此方法，属于服务端配置问题：告知用户，不要重试"),
    409: ("business", "与 ERP 现有数据冲突：换一个业务标识（如 orderNumber / partCode），或改用 update"),
    422: ("param", "参数格式或取值不合法：按 message 修正后重试"),
    429: ("system", "被限流：稍等后重试一次，并减少并发调用"),
    500: ("system", "ERP 内部错误：可重试一次；仍失败请告知用户"),
    502: ("system", "ERP 网关错误：" + _RETRY_HINT),
    503: ("system", "ERP 暂不可用：" + _RETRY_HINT),
    504: ("system", "ERP 网关超时：" + _RETRY_HINT),
}

_DEFAULT_BUSINESS_HINT = "ERP 拒绝了该操作：先读 message 判断原因，必要时先查询再重试，不要重复提交"


def _explain(code: int) -> tuple[ErrorType, str]:
    rule = _CODE_RULES.get(code)
    if rule:
        return rule
    if code >= 500:
        return ("system", _RETRY_HINT)
    if code >= 400:
        return ("business", _DEFAULT_BUSINESS_HINT)
    return ("business", _DEFAULT_BUSINESS_HINT)


def _backend_message(raw: dict[str, Any]) -> str:
    """从 http_base 的兜底结构里挖出后端真实 message。

    http_base 对非 200 返回 {"code": 状态码, "message": "HTTP Error: xxx", "data": <后端响应体>}，
    真正的原因在后端响应体里，这里取出来，避免模型只看到 "HTTP Error: 409"。
    """
    message = ""
    body = raw.get("data")
    if isinstance(body, dict) and body.get("message"):
        message = str(body["message"])
        detail = body.get("data")
        if isinstance(detail, (dict, list)):
            text = json.dumps(detail, ensure_ascii=False)
            if text not in ("{}", "[]"):
                message = f"{message} | {text}"
    if not message:
        message = str(raw.get("message") or "未知错误")
    return message[:_MESSAGE_LIMIT]


def _meta(data: Any) -> dict[str, Any] | None:
    """给模型「还有多少条」的信息——比截断本身更重要，不然它不知道要不要翻页。"""
    if isinstance(data, dict):
        for key in ("records", "list", "rows", "items"):
            rows = data.get(key)
            if isinstance(rows, list):
                meta: dict[str, Any] = {"returned": len(rows)}
                for k in ("total", "current", "size", "pages"):
                    if data.get(k) is not None:
                        meta[k] = data[k]
                return meta
        return None
    if isinstance(data, list):
        return {"returned": len(data)}
    return None


def classify(raw: Any) -> ToolResult:
    """把 erp_client 返回值归一成信封。成功与失败的判定只在这里做一次。"""
    if not isinstance(raw, dict) or "code" not in raw:
        return ToolResult(ok=True, code=0, data=raw, meta=_meta(raw))

    code = raw.get("code")
    if code in (0, 200):
        data = raw.get("data")
        return ToolResult(ok=True, code=0, data=data, meta=_meta(data))

    if not isinstance(code, int):
        return ToolResult(
            ok=False, code=500, error_type="system",
            message=f"响应格式异常: code={code!r}"[:_MESSAGE_LIMIT],
            hint="工具返回结构不符合预期，请告知用户检查 MCP Server 与 ERP 的版本是否匹配",
        )

    error_type, hint = _explain(code)
    return ToolResult(
        ok=False, code=code, error_type=error_type,
        message=_backend_message(raw), hint=hint,
    )


# --------------------------------------------------------------------------
# 参数校验：出站前拦掉，不浪费一次网络往返
# --------------------------------------------------------------------------
def ensure(condition: Any, message: str, hint: str = "") -> None:
    if not condition:
        raise ParamError(message, hint)


def require_text(field: str, value: Any, hint: str = "") -> str:
    ensure(
        isinstance(value, str) and value.strip() != "",
        f"{field} 不能为空",
        hint or f"传入 {field} 的实际取值，空字符串会被后端拒绝",
    )
    return value.strip()


def check_page(current: Any = 1, size: Any = 10) -> tuple[int, int]:
    ensure(
        isinstance(current, int) and current >= 1,
        f"current 必须是 >=1 的整数，收到 {current!r}",
        "页码从 1 开始",
    )
    ensure(
        isinstance(size, int) and 1 <= size <= MAX_PAGE_SIZE,
        f"size 必须在 1..{MAX_PAGE_SIZE} 之间，收到 {size!r}",
        f"单页上限 {MAX_PAGE_SIZE} 条，需要更多数据请翻页而不是放大 size",
    )
    return current, size


def check_enum(field: str, value: Any, allowed: dict[Any, str]) -> Any:
    if value is None:
        return None
    ensure(
        value in allowed,
        f"{field} 取值 {value!r} 非法",
        "可选值：" + "、".join(f"{k}={v}" for k, v in allowed.items()),
    )
    return value


def parse_json_arg(field: str, value: Any) -> dict[str, Any]:
    """订单类工具收的是 JSON 字符串，解析失败属于参数错误，不是 ERP 异常。"""
    if isinstance(value, dict):
        return value
    ensure(
        isinstance(value, str) and value.strip() != "",
        f"{field} 为空，需要一个 JSON 对象字符串",
        _JSON_HINT,
    )
    try:
        parsed = json.loads(value)
    except ValueError as exc:
        raise ParamError(f"{field} 不是合法 JSON: {exc}", _JSON_HINT) from exc
    ensure(
        isinstance(parsed, dict),
        f"{field} 必须是 JSON 对象，收到 {type(parsed).__name__}",
        _JSON_HINT,
    )
    return parsed


# --------------------------------------------------------------------------
# 输出预算：按 token 估算，先压分页再截断，任何一层都保持 JSON 合法
# --------------------------------------------------------------------------
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：中日韩字符 ≈1.5 token/字，其余 ≈0.25 token/字符。

    不引第三方 tokenizer：估算偏保守即可，预算本身是软上限。
    """
    cjk = len(_CJK.findall(text))
    return (cjk * 3) // 2 + (len(text) - cjk) // 4


def _within_budget(result: ToolResult) -> bool:
    text = serialize(result)
    return estimate_tokens(text) <= MCP_RESULT_MAX_TOKENS and len(text) <= MCP_RESULT_MAX_CHARS


_ROWS_KEYS = ("records", "list", "rows", "items")


def _rows_of(data: Any) -> tuple[str | None, list[Any] | None]:
    if isinstance(data, dict):
        for key in _ROWS_KEYS:
            if isinstance(data.get(key), list):
                return key, data[key]
        return None, None
    if isinstance(data, list):
        return "", data
    return None, None


def _with_rows(data: Any, key: str | None, rows: list[Any]) -> Any:
    if key == "":
        return rows
    return {**data, key: rows}


def _clip_strings(obj: Any, limit: int, counter: list[int]) -> Any:
    if isinstance(obj, str):
        if len(obj) <= limit:
            return obj
        counter[0] += len(obj) - limit
        return f"{obj[:limit]}…(+{len(obj) - limit}字符)"
    if isinstance(obj, list):
        return [_clip_strings(item, limit, counter) for item in obj]
    if isinstance(obj, dict):
        return {key: _clip_strings(value, limit, counter) for key, value in obj.items()}
    return obj


def _dump_artifact(name: str, text: str) -> list[dict[str, Any]] | None:
    """全量落到磁盘，信封里只给引用：摘要进上下文，全量在外部。"""
    if not MCP_RESULT_DUMP_DIR:
        return None
    try:
        directory = Path(MCP_RESULT_DUMP_DIR)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{name}-{int(time.time() * 1000)}.json"
        path.write_text(text, encoding="utf-8")
        return [{"name": name, "path": str(path), "bytes": len(text.encode("utf-8"))}]
    except OSError as exc:  # 落盘失败不能影响工具本身
        logger.warning("dump artifact failed for %s: %s", name, exc)
        return None


def _fit(result: ToolResult, name: str) -> ToolResult:
    """超预算时依次降级：压分页 → 截长字符串 → 给预览。每一级都保持 JSON 合法。"""
    if _within_budget(result):
        return result

    full = serialize(result)
    artifacts = _dump_artifact(name, full)

    candidate = result
    key, rows = _rows_of(result.data)
    if rows is not None and len(rows) > 1:
        keep = len(rows)
        while keep > 1:
            keep //= 2
            trial = result.model_copy(deep=True)
            trial.data = _with_rows(result.data, key, rows[:keep])
            trial.meta = {
                **(result.meta or {}),
                "returned": keep,
                "truncated": True,
                "dropped": len(rows) - keep,
            }
            trial.hint = _TRUNCATE_HINT
            trial.artifacts = artifacts
            candidate = trial
            if _within_budget(trial):
                return trial

    # 单条记录本身就超预算：先截超长字符串
    counter = [0]
    clipped = candidate.model_copy(deep=True)
    clipped.data = _clip_strings(clipped.data, _STRING_CLIP, counter)
    clipped.meta = {**(candidate.meta or {}), "truncated": True, "clipped_chars": counter[0] or None}
    clipped.meta = {k: v for k, v in clipped.meta.items() if v is not None}
    clipped.hint = _TRUNCATE_HINT
    clipped.artifacts = artifacts
    if _within_budget(clipped):
        return clipped

    # 最后一道：只给首尾预览，仍然是合法 JSON（预览放在字符串字段里）
    text = serialize(clipped)
    head = text[: int(MCP_RESULT_MAX_CHARS * 0.6)]
    tail = text[-int(MCP_RESULT_MAX_CHARS * 0.3):]
    return ToolResult(
        ok=True,
        code=clipped.code,
        data={
            "preview": f"{head}\n…[truncated {len(text) - len(head) - len(tail)} chars]…\n{tail}",
        },
        meta={**(result.meta or {}), "truncated": True},
        hint=_TRUNCATE_HINT,
        artifacts=artifacts,
    )


# --------------------------------------------------------------------------
# 装饰器
# --------------------------------------------------------------------------
def erp_tool(fn: Callable[..., Any]) -> Callable[..., Any]:
    """统一信封出口：计时、异常分层、预算控制都在这。

    用法（顺序不能反，mcp.tool() 必须在最外层）：

        @mcp.tool()
        @erp_tool
        async def order_page(...) -> str:
            ...
    """

    @wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> str:
        started = time.perf_counter()
        try:
            result = classify(await fn(*args, **kwargs))
        except ParamError as exc:
            result = ToolResult(
                ok=False, code=400, error_type="param",
                message=str(exc)[:_MESSAGE_LIMIT], hint=exc.hint or "",
            )
        except Exception as exc:  # 未预期异常兜底：分类为 system，绝不把 traceback 丢给模型
            logger.exception("erp tool %s failed", getattr(fn, "__name__", "?"))
            result = ToolResult(
                ok=False, code=500, error_type="system",
                message=f"{type(exc).__name__}: {exc}"[:_MESSAGE_LIMIT],
                hint=_RETRY_HINT,
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "tool=%s ok=%s code=%s error_type=%s duration_ms=%s",
            getattr(fn, "__name__", "?"), result.ok, result.code, result.error_type, elapsed_ms,
        )
        if not result.hint:
            result.hint = None
        return serialize(_fit(result, getattr(fn, "__name__", "tool")))

    # mcp.tool() 会读签名推断参数与返回类型；内层函数返回的是原始响应，
    # 真正出站的是 JSON 字符串，所以这里把返回注解固定成 str。
    wrapper.__signature__ = signature(fn).replace(return_annotation=str)  # type: ignore[attr-defined]
    return wrapper
