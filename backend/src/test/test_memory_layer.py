"""记忆层验证测试（单层：偏好字典 + 情节摘要）。

设计原则：**不依赖 MongoDB、Docker、DeepSeek、langchain**，用内存假 Store 跑，
所以 `python -m src.test.test_memory_layer` 在任何 Python 3.10+ 上都能跑通。

覆盖：
- P0 修复：偏好合并不再丢字段、提取维度补全
- 命名空间（偏好 / 情节 / 组织策略）与用户隔离
- 情节归档幂等 + 条数上限淘汰
- 注入摘要（有界、只放高信号内容）+ 注入缓存
- remember 显式写入与覆盖
- 按需检索
- 旧三层语义记忆的一次性迁移
- 容错（Store 报错不能抛到主流程）

子Agent 工具匹配和中间件集成测试放在末尾，缺依赖时自动跳过。
"""
from __future__ import annotations

import sys
import traceback
from datetime import datetime, timedelta
from typing import List, Optional

from src.agent.memory import MemoryConfig, MemoryKeeper, episodic_ns, preferences_ns
from src.agent.memory import namespaces as ns
from src.agent.memory.extractor import extract_preferences, summarize_episode

# ---------------------------------------------------------------- 测试脚手架

_RESULTS: List[tuple] = []


def test(func):
    _RESULTS.append(func)
    return func


class FakeItem:
    def __init__(self, namespace, key, value):
        self.namespace = tuple(namespace)
        self.key = key
        self.value = value


class FakeStore:
    """最小 BaseStore 替身：只实现 get/put/search/delete。"""

    def __init__(self, fail: bool = False):
        self.data = {}
        self.fail = fail
        self.calls = {"get": 0, "put": 0, "search": 0, "delete": 0}

    def _key(self, namespace, key):
        return (tuple(namespace), key)

    def get(self, namespace, key):
        self.calls["get"] += 1
        if self.fail:
            raise RuntimeError("store down")
        return FakeItem(namespace, key, self.data.get(self._key(namespace, key)))

    def put(self, namespace, key, value):
        self.calls["put"] += 1
        if self.fail:
            raise RuntimeError("store down")
        self.data[self._key(namespace, key)] = value
        return FakeItem(namespace, key, value)

    def search(self, namespace, limit: int = 100, **kwargs):
        self.calls["search"] += 1
        if self.fail:
            raise RuntimeError("store down")
        target = tuple(namespace)
        items = [FakeItem(n, k, v) for (n, k), v in self.data.items() if n == target]
        return items[:limit]

    def delete(self, namespace, key):
        self.calls["delete"] += 1
        if self.fail:
            raise RuntimeError("store down")
        self.data.pop(self._key(namespace, key), None)


class Msg:
    """最简消息替身，模拟 LangChain 消息的接口面。"""

    def __init__(self, type_: str, content: str = "", tool_calls=None, name: Optional[str] = None):
        self.type = type_
        self.content = content
        self.tool_calls = tool_calls or []
        self.name = name


def _iso(days_ago: float = 0.0) -> str:
    return (datetime.now() - timedelta(days=days_ago)).isoformat(timespec="seconds")


def _cfg(**overrides) -> MemoryConfig:
    base = MemoryConfig()
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


# ---------------------------------------------------------------- 偏好合并

@test
def test_preferences_merge_keeps_previous_fields():
    """P0-1：旧实现整键覆盖，第二次写入会清掉第一次的字段。"""
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")

    keeper.merge_preferences({"preferred_chart_type": "pie"})
    keeper.merge_preferences({"preferred_output": "table"})

    prefs = keeper.load_preferences()
    assert prefs.get("preferred_chart_type") == "pie", f"旧字段被覆盖: {prefs}"
    assert prefs.get("preferred_output") == "table", f"新字段未写入: {prefs}"

    # 显式复现旧行为，证明这个断言确实在防回归
    legacy_store = FakeStore()
    legacy_store.put(("user-preferences", "u1"), "preferences", {"preferred_chart_type": "pie"})
    legacy_store.put(("user-preferences", "u1"), "preferences", {"preferred_output": "table"})
    assert legacy_store.get(("user-preferences", "u1"), "preferences").value == {
        "preferred_output": "table"
    }, "旧行为复现失败，说明测试没有真正覆盖该 Bug"


@test
def test_preferences_merge_list_union_with_cap():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1", _cfg(max_recent_suppliers=3))

    keeper.merge_preferences({"recent_suppliers": ["A", "B"]})
    keeper.merge_preferences({"recent_suppliers": ["C", "A"]})

    suppliers = keeper.load_preferences()["recent_suppliers"]
    assert suppliers[0] == "C", suppliers
    assert "A" in suppliers and "B" in suppliers
    assert len(suppliers) <= 3, suppliers


# ---------------------------------------------------------------- 偏好抽取

@test
def test_extract_chart_and_output_preferences():
    """P0-2：祈使语境下的偏好也能抽出来，不再要求"以后/默认/总是"。"""
    messages = [
        Msg("human", "帮我用饼图展示各供应商占比"),
        Msg("ai", "", tool_calls=[{"name": "supplier_page", "args": {}}]),
        Msg("human", "输出用表格"),
    ]
    updates = extract_preferences(messages)
    assert updates.get("preferred_chart_type") == "pie", updates
    assert updates.get("preferred_output") == "table", updates


@test
def test_extract_recent_suppliers_from_tool_calls():
    messages = [
        Msg("human", "查一下恒力机械的供货情况"),
        Msg("ai", "", tool_calls=[
            {"name": "supplier_query", "args": {"name": "恒力机械"}},
            {"name": "supplier_query", "args": {"name": "力帆实业"}},
        ]),
    ]
    updates = extract_preferences(messages)
    assert "恒力机械" in updates.get("recent_suppliers", []), updates
    assert updates.get("recent_queries"), updates


@test
def test_extract_supplier_fallback_regex():
    """正则兜底：要能剥掉"这两家"这类指示词，不能抽出一长串废话。"""
    messages = [Msg("human", "对比一下春风动力和钱江摩托这两家供应商")]
    updates = extract_preferences(messages)
    names = updates.get("recent_suppliers", [])
    assert "钱江摩托" in names, updates
    assert all(len(n) <= 12 for n in names), names


@test
def test_negation_and_temporary_requests_are_not_stored():
    updates = extract_preferences([Msg("human", "这次先不用饼图，临时用表格吧")])
    assert "preferred_chart_type" not in updates, updates


# ---------------------------------------------------------------- 命名空间

@test
def test_namespace_layout():
    assert preferences_ns("alice") == ("user-preferences", "alice")
    assert episodic_ns("alice") == ("memories", "alice", "episodic")
    assert ns.semantic_ns("alice") == ("memories", "alice", "semantic")
    assert ns.org_policies_ns() == ("memories", "org", "policies")

    info = ns.parse(episodic_ns("alice"))
    assert info["is_memory"] and not info["is_org"] and info["type"] == "episodic"
    assert ns.user_of(episodic_ns("alice")) == "alice"


@test
def test_user_isolation_by_namespace():
    store = FakeStore()
    MemoryKeeper(store, "alice").merge_preferences({"preferred_chart_type": "pie"})
    MemoryKeeper(store, "bob").merge_preferences({"preferred_chart_type": "bar"})
    MemoryKeeper(store, "alice").add_episode("t-1", summary="alice 的会话")

    assert MemoryKeeper(store, "alice").load_preferences()["preferred_chart_type"] == "pie"
    assert MemoryKeeper(store, "bob").load_preferences()["preferred_chart_type"] == "bar"
    assert MemoryKeeper(store, "bob").recent_episodes() == []


# ---------------------------------------------------------------- 情节

@test
def test_episode_archive_is_idempotent():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")
    keeper.add_episode("t-1", summary="第一次摘要")
    keeper.add_episode("t-1", summary="第二次摘要")

    episodes = keeper.recent_episodes()
    assert len(episodes) == 1, episodes
    assert episodes[0]["summary"] == "第二次摘要"


@test
def test_episode_count_is_capped():
    """条数上限替代原来的遗忘扫描：写第 N+1 条时淘汰最旧的。"""
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1", _cfg(max_episodes=3))
    for index in range(6):
        keeper.add_episode(f"t-{index}", summary=f"会话 {index}")

    episodes = keeper.recent_episodes()
    assert len(episodes) == 3, [e["thread_id"] for e in episodes]
    assert "t-0" not in [e["thread_id"] for e in episodes]


@test
def test_old_episodes_leave_the_brief_but_stay_stored():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1", _cfg(warm_episode_days=7))
    keeper.add_episode("t-new", summary="新会话")
    keeper.add_episode("t-old", summary="老会话")

    # 改造老会话的时间戳，让它超出注入窗口
    key = ("memories", "u1", "episodic")
    store.data[(key, "ep_t-old")]["created_at"] = _iso(30)

    assert [e["thread_id"] for e in keeper.recent_episodes()] == ["t-new"]
    brief = keeper.build_warm_brief()
    assert "新会话" in brief and "老会话" not in brief, brief
    # 但老会话仍在库里，read_memory 还能找到
    assert "老会话" in keeper.search_text("老会话"), keeper.search_text("老会话")


# ---------------------------------------------------------------- 注入摘要

@test
def test_warm_brief_contains_preferences_notes_and_episodes():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")
    keeper.merge_preferences({"preferred_chart_type": "bar"})
    keeper.remember("单笔采购不超过 50 万", key="budget_cap")
    keeper.add_episode("t-1", summary="对比了三家供应商的供货能力")

    brief = keeper.build_warm_brief()
    assert "图表类型偏好：bar" in brief, brief
    assert "单笔采购不超过 50 万" in brief, brief
    assert "对比了三家供应商" in brief, brief


@test
def test_warm_brief_is_bounded():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1", _cfg(warm_brief_chars=20, max_warm_episodes=5))
    keeper.add_episode("t-1", summary="很长的摘要" * 200)

    brief = keeper.build_warm_brief()
    assert len(brief) < 500, len(brief)


@test
def test_remember_overwrites_same_key():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")
    keeper.remember("用饼图", key="preferred_chart_type")
    keeper.remember("用柱状图", key="preferred_chart_type")

    notes = keeper.load_preferences()["notes"]
    assert len(notes) == 1, notes
    assert notes[0]["content"] == "用柱状图"
    brief = keeper.build_warm_brief()
    assert "柱状图" in brief and "用饼图" not in brief, brief


@test
def test_injection_cache_avoids_store_round_trips():
    """一次缓存窗口内重复注入不应该反复读 Store（原来每次模型调用 4 次往返）。"""
    try:
        from langchain_core.messages import SystemMessage
        from src.agent.middlewares.warm_memory import WARM_MEMORY_SLOT, invalidate, WarmMemoryMiddleware
    except Exception:
        print("    [skip] langchain 不可用")
        return

    from types import SimpleNamespace

    store = FakeStore()
    MemoryKeeper(store, "cache-u").merge_preferences({"preferred_chart_type": "pie"})
    invalidate("cache-u")

    def refresh():
        request = SimpleNamespace(
            system_message=SystemMessage(content=WARM_MEMORY_SLOT),
            override=lambda **kw: SimpleNamespace(**kw),
        )
        return WarmMemoryMiddleware(store, "cache-u")._refresh(request)

    first = refresh()
    calls_after_first = dict(store.calls)
    refresh()
    refresh()
    assert store.calls == calls_after_first, (calls_after_first, store.calls)
    assert "pie" in str(first.system_message.content_blocks), first.system_message.content_blocks

    # 写入后立刻失效，不能读到旧缓存
    MemoryKeeper(store, "cache-u").merge_preferences({"preferred_output": "table"})
    invalidate("cache-u")
    assert "table" in str(refresh().system_message.content_blocks)


@test
def test_injection_cache_does_not_pin_a_failure():
    """Store 挂掉时不能把空摘要钉住一个缓存窗口：恢复后下一条消息就要看到真实记忆。"""
    try:
        from langchain_core.messages import SystemMessage
        from src.agent.middlewares.warm_memory import WARM_MEMORY_SLOT, invalidate, WarmMemoryMiddleware
    except Exception:
        print("    [skip] langchain 不可用")
        return

    from types import SimpleNamespace

    store = FakeStore()
    MemoryKeeper(store, "flaky-u").merge_preferences({"preferred_chart_type": "pie"})
    invalidate("flaky-u")

    def refresh():
        request = SimpleNamespace(
            system_message=SystemMessage(content=WARM_MEMORY_SLOT),
            override=lambda **kw: SimpleNamespace(**kw),
        )
        return WarmMemoryMiddleware(store, "flaky-u")._refresh(request)

    store.fail = True
    assert "pie" not in str(refresh().system_message.content_blocks)
    store.fail = False
    assert "pie" in str(refresh().system_message.content_blocks)


# ---------------------------------------------------------------- 检索

@test
def test_search_text_hits_and_misses():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")
    keeper.merge_preferences({"recent_suppliers": ["恒力机械", "力帆实业"]})
    keeper.add_episode("t-1", summary="对比三家供应商，恒力机械交期最短")

    hits = keeper.search_text("恒力机械")
    assert "恒力机械" in hits, hits
    assert "没有找到" in keeper.search_text("不存在的主题"), keeper.search_text("不存在的主题")


@test
def test_internal_marker_is_not_leaked():
    """`_legacy_folded` 是内部标记，不能出现在调用方拿到的偏好字典里。"""
    store = FakeStore()
    store.put(("user-preferences", "u1"), "preferences",
              {"preferred_chart_type": "pie", "_legacy_folded": True})
    prefs = MemoryKeeper(store, "u1").load_preferences()
    assert prefs == {"preferred_chart_type": "pie"}, prefs


@test
def test_search_dedupes_same_content():
    store = FakeStore()
    keeper = MemoryKeeper(store, "u1")
    keeper.remember("恒力机械交期最短", key="supplier_note")
    keeper.add_episode("t-1", summary="恒力机械交期最短")

    hits = keeper.search("恒力机械")
    texts = [text for text, _ in hits]
    assert len(texts) == len(set(texts)), texts


# ---------------------------------------------------------------- 旧数据迁移

@test
def test_legacy_semantic_is_folded_once():
    store = FakeStore()
    store.put(("memories", "u1", "semantic"), "sem_1",
              {"id": "sem_1", "type": "semantic", "content": "pie", "key": "preferred_chart_type"})
    store.put(("memories", "u1", "semantic"), "sem_2",
              {"id": "sem_2", "type": "semantic", "content": "旧值", "key": "note",
               "invalidated_at": "2024-01-01T00:00:00"})

    prefs = MemoryKeeper(store, "u1").load_preferences()
    assert prefs.get("preferred_chart_type") == "pie", prefs
    assert all(n["content"] != "旧值" for n in prefs.get("notes", [])), prefs

    # 迁移只做一次：再读不应该再查旧命名空间
    before = dict(store.calls)
    MemoryKeeper(store, "u1").load_preferences()
    assert store.calls["search"] == before["search"], (before, store.calls)


# ---------------------------------------------------------------- 容错

@test
def test_store_failure_never_raises():
    broken = FakeStore(fail=True)
    keeper = MemoryKeeper(broken, "u1")
    assert keeper.load_preferences() == {}
    assert keeper.build_warm_brief() == ""
    keeper.merge_preferences({"preferred_chart_type": "pie"})  # 不能抛异常
    assert keeper.load_preferences() == {}
    assert keeper.add_episode("t-1", summary="x") is None
    assert keeper.remember("x") == {}
    assert keeper.search("x") == []


@test
def test_missing_store_is_noop():
    keeper = MemoryKeeper(None, "u1")
    assert keeper.available is False
    assert keeper.build_warm_brief() == ""
    assert keeper.remember("x") == {}


# ---------------------------------------------------------------- 情节摘要

@test
def test_summarize_episode_from_messages():
    digest = summarize_episode(
        [Msg("human", "对比一下供应商"),
         Msg("ai", "", tool_calls=[{"name": "supplier_query", "args": {"name": "恒力机械"}}]),
         Msg("ai", "恒力机械交期最短。")],
        thread_id="t-42",
    )
    assert digest["thread_id"] == "t-42", digest
    assert "对比一下供应商" in digest["summary"], digest
    assert "supplier_query" in digest["tools"], digest


# ---------------------------------------------------------------- 集成（缺依赖则跳过）

@test
def test_middleware_writes_preferences_and_episode():
    try:
        from langchain.agents.middleware import AgentMiddleware  # noqa: F401
    except Exception:
        print("    [skip] langchain 不可用")
        return

    from src.agent.middlewares.memory_update import MemoryUpdateMiddleware

    store = FakeStore()
    state = {"messages": [
        Msg("human", "以后都用饼图"),
        Msg("ai", "", tool_calls=[{"name": "supplier_query", "args": {"name": "恒力机械"}}]),
        Msg("ai", "好的，已生成对比报告。"),
    ]}

    class FakeRuntime:
        config = {"configurable": {"thread_id": "t-mw"}}

    assert MemoryUpdateMiddleware(store=store, user_id="u1").after_agent(state, FakeRuntime()) is None

    keeper = MemoryKeeper(store, "u1")
    assert keeper.load_preferences().get("preferred_chart_type") == "pie"
    assert keeper.load_preferences().get("recent_suppliers") == ["恒力机械"]
    assert [e["thread_id"] for e in keeper.recent_episodes()] == ["t-mw"]

    # Store 全量报错时中间件也不能抛异常
    assert MemoryUpdateMiddleware(store=FakeStore(fail=True), user_id="u1").after_agent(
        state, FakeRuntime()) is None
    # 空 state 也不能炸
    assert MemoryUpdateMiddleware(store=store, user_id="u1").after_agent({}, FakeRuntime()) is None
    assert MemoryUpdateMiddleware(store=None, user_id="u1").after_agent(
        {"messages": [Msg("human", "hi")]}, FakeRuntime()) is None


@test
def test_chitchat_does_not_take_an_episode_slot():
    """问候不调工具、目标又短，不该占掉 50 个情节位中的一个。"""
    try:
        from langchain.agents.middleware import AgentMiddleware  # noqa: F401
    except Exception:
        print("    [skip] langchain 不可用")
        return

    from src.agent.middlewares.memory_update import MemoryUpdateMiddleware

    class FakeRuntime:
        config = {"configurable": {"thread_id": "t-chat"}}

    store = FakeStore()
    state = {"messages": [Msg("human", "你好"), Msg("ai", "你好，有什么可以帮您？")]}
    MemoryUpdateMiddleware(store=store, user_id="u1").after_agent(state, FakeRuntime())
    assert MemoryKeeper(store, "u1").recent_episodes() == []

    # 真正的任务（调了工具）还是要归档
    state = {"messages": [
        Msg("human", "查一下恒力机械"),
        Msg("ai", "", tool_calls=[{"name": "supplier_query", "args": {"name": "恒力机械"}}]),
        Msg("ai", "恒力机械交期最短。"),
    ]}
    MemoryUpdateMiddleware(store=store, user_id="u1").after_agent(state, FakeRuntime())
    assert len(MemoryKeeper(store, "u1").recent_episodes()) == 1


@test
def test_subagent_tool_matching():
    try:
        from langchain_core.tools import BaseTool
    except Exception:
        print("    [skip] langchain 不可用")
        return

    try:
        import deepagents  # noqa: F401
    except Exception:  # deepagents 未安装时注入替身，只为验证匹配逻辑
        stub = type(sys)("deepagents")
        stub.SubAgent = object
        sys.modules["deepagents"] = stub

    from src.agent.subagents.loader import resolve_subagent_tools

    class FakeTool(BaseTool):
        name: str = ""
        description: str = ""

        def _run(self, *args, **kwargs):
            return ""

    tools = [FakeTool(name=name) for name in
             ("order_create", "order_page", "supplier_query", "reorder_item")]

    specs = resolve_subagent_tools(
        [{"name": "sa", "description": "d", "system_prompt": "p", "tools": ["order"]}],
        tools,
    )
    matched = [t.name for t in specs[0]["tools"]]
    assert "order_create" in matched and "order_page" in matched, matched
    assert "reorder_item" not in matched, f"子串误命中: {matched}"
    assert "supplier_query" not in matched, matched


# ---------------------------------------------------------------- 入口

def main() -> int:
    failed = 0
    for func in _RESULTS:
        name = func.__name__
        try:
            func()
            print(f"  PASS  {name}")
        except Exception:
            failed += 1
            print(f"  FAIL  {name}")
            traceback.print_exc()
    total = len(_RESULTS)
    print(f"\n{total - failed}/{total} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
