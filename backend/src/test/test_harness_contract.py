"""Harness 契约测试：DSL 校验、阶段转移守卫、词表对齐、成本指标。

设计原则：
- 不依赖 LLM / 网络 / MongoDB，纯函数 + 状态字典，可在 CI 里秒级运行；
- 只测「契约」，不测框架行为（框架自己的行为由 test_hybrid_review 覆盖）；
- 前后端词表对齐是真跨文件断言，不是两边各写一份常量自己证明自己。
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from langchain_core.messages import HumanMessage

from src.agent.harness import (
    ALLOWED_TRANSITIONS,
    PHASE_ORDER,
    TODO_STATUS_TO_FRONTEND,
    HarnessConfigError,
    HarnessPhaseMiddleware,
    _build_plan_from_todos,
    _transition,
    _validate_config,
    coerce_phase,
    load_harness_config,
    normalize_todos,
    phase_labels,
)
from src.agent.review_policy import ReviewPolicy, reset_route_stats, route_stats
from src.agent.schema import Phase

REPO_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_TYPES = REPO_ROOT / "frontend" / "src" / "lib" / "types.ts"

BASE_CONFIG = {
    "phases": [
        {"name": "planning", "label": "P"},
        {"name": "executing", "label": "E"},
        {"name": "reviewing", "label": "R"},
        {"name": "result", "label": "D"},
    ],
    "review": {"mode": "auto", "max_iterations": 3},
    "rubrics": {"default": "1. 完成任务"},
}


def config_with(**overrides) -> dict:
    cfg = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
           for k, v in BASE_CONFIG.items()}
    cfg.update(overrides)
    return cfg


class ConfigValidationTests(unittest.TestCase):
    """配置写错必须吵，不能静默失效。"""

    def test_shipped_config_is_valid(self):
        cfg = load_harness_config()
        self.assertEqual([p["name"] for p in cfg["phases"]], [p.value for p in PHASE_ORDER])
        self.assertEqual(cfg["review"]["max_iterations"], 3)
        self.assertTrue(cfg["rubrics"]["default"].strip())

    def test_rejects_reordered_phases(self):
        cfg = config_with(phases=[
            {"name": "planning", "label": "P"},
            {"name": "reviewing", "label": "R"},
            {"name": "executing", "label": "E"},
            {"name": "result", "label": "D"},
        ])
        with self.assertRaises(HarnessConfigError):
            _validate_config(cfg)

    def test_rejects_missing_phase(self):
        cfg = config_with(phases=[
            {"name": "planning", "label": "P"},
            {"name": "executing", "label": "E"},
            {"name": "result", "label": "D"},
        ])
        with self.assertRaises(HarnessConfigError):
            _validate_config(cfg)

    def test_rejects_unknown_phase_name(self):
        cfg = config_with(phases=[
            {"name": "planning", "label": "P"},
            {"name": "executing", "label": "E"},
            {"name": "reviewing", "label": "R"},
            {"name": "done", "label": "D"},  # 前端词表，不是 DSL 阶段
        ])
        with self.assertRaises(HarnessConfigError):
            _validate_config(cfg)

    def test_rejects_bad_max_iterations(self):
        for bad in (0, -1, "3", 3.5, True):
            with self.subTest(bad=bad):
                with self.assertRaises(HarnessConfigError):
                    _validate_config(config_with(review={"max_iterations": bad}))

    def test_rejects_missing_default_rubric(self):
        with self.assertRaises(HarnessConfigError):
            _validate_config(config_with(rubrics={"analysis": "只有分类标准"}))

    def test_rejects_bad_task_type_keywords(self):
        with self.assertRaises(HarnessConfigError):
            _validate_config(config_with(task_types={"analysis": {"keywords": "分析"}}))

    def test_broken_file_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.yaml"
            path.write_text("phases: [\n  broken: [", encoding="utf-8")
            cfg = load_harness_config(path)
        # 降级但必须仍然可用（phases 存在，前端 label 不会空）
        self.assertEqual([p["name"] for p in cfg["phases"]], [p.value for p in PHASE_ORDER])

    def test_loaded_file_flows_into_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ok.yaml"
            path.write_text(
                "\n".join([
                    "phases:",
                    "  - {name: planning,  label: '规划'}",
                    "  - {name: executing, label: '执行'}",
                    "  - {name: reviewing, label: '审查'}",
                    "  - {name: result,    label: '完成'}",
                    "review: {max_iterations: 2}",
                    "rubrics:",
                    "  default: '1. 完成任务'",
                ]),
                encoding="utf-8",
            )
            labels = phase_labels(load_harness_config(path))
        self.assertEqual(labels["result"], "完成")
        self.assertEqual(labels["thinking"], "💭 思考中")


class TransitionGuardTests(unittest.TestCase):
    """phase 是状态机，不是标签：非法迁移必须被拒绝。"""

    def test_happy_path_end_to_end(self):
        current = None
        for target in (Phase.planning, Phase.executing, Phase.reviewing, Phase.result):
            current = _transition(current, target)
            self.assertEqual(current, target)

    def test_next_turn_returns_to_planning(self):
        # 多轮对话：上一轮终态 result，下一轮 before_agent 要能回到 planning
        self.assertEqual(_transition("result", Phase.planning), Phase.planning)
        self.assertEqual(_transition("result", Phase.result), Phase.result)

    def test_revision_loop_reenters_executing(self):
        # rubric 打回后模型重跑工具：reviewing → executing 必须允许
        self.assertEqual(_transition("reviewing", Phase.executing), Phase.executing)
        self.assertEqual(_transition("reviewing", Phase.reviewing), Phase.reviewing)

    def test_rejects_illegal_transitions(self):
        for current, target in [
            ("thinking", Phase.result),
            ("result", Phase.executing),
            ("result", Phase.reviewing),
            (None, Phase.executing),
            (None, Phase.result),
        ]:
            with self.subTest(current=current, target=target):
                self.assertIsNone(_transition(current, target))

    def test_idempotent_write_is_allowed(self):
        self.assertEqual(_transition("planning", Phase.planning), Phase.planning)

    def test_coerce_handles_checkpoint_roundtrip(self):
        # checkpoint 反序列化后 Phase 会退化成纯 str，必须能归一
        self.assertEqual(coerce_phase("planning"), Phase.planning)
        self.assertEqual(coerce_phase(Phase.planning), Phase.planning)
        self.assertIsNone(coerce_phase("bogus"))
        self.assertIsNone(coerce_phase(None))

    def test_transition_table_only_targets_real_phases(self):
        for source, targets in ALLOWED_TRANSITIONS.items():
            if source is not None:
                self.assertIsInstance(source, Phase)
            for target in targets:
                self.assertIsInstance(target, Phase)

    def test_after_agent_rejects_unknown_verdict(self):
        middleware = HarnessPhaseMiddleware()
        update = middleware.after_agent(
            {
                "messages": [],
                "phase": "executing",
                "rubric": "1. 完成任务",
                "_rubric_status": "some_future_verdict",
                "_rubric_evaluations": [],
            },
            None,
        )
        self.assertEqual(update["review_result"]["verdict"], "grader_error")
        self.assertEqual(update["phase"], "result")


class PhaseLabelTests(unittest.TestCase):
    def test_every_phase_has_label(self):
        labels = phase_labels()
        for phase in Phase:
            self.assertIn(phase.value, labels, f"{phase.value} 缺少前端 label")

    def test_labels_are_derived_not_hardcoded(self):
        labels = phase_labels(config_with(phases=[
            {"name": "planning", "label": "①"},
            {"name": "executing", "label": "②"},
            {"name": "reviewing", "label": "③"},
            {"name": "result", "label": "④"},
        ]))
        self.assertEqual([labels["planning"], labels["executing"], labels["reviewing"], labels["result"]],
                         ["①", "②", "③", "④"])


class TodoContractTests(unittest.TestCase):
    def test_completed_maps_to_complete(self):
        items = normalize_todos([{"content": "查库存", "status": "completed"}])
        self.assertEqual(items[0]["status"], "complete")

    def test_all_statuses_survive_projection(self):
        items = normalize_todos([
            {"content": "a", "status": "pending"},
            {"content": "b", "status": "in_progress"},
            {"content": "c", "status": "completed"},
            {"content": "d", "status": "cancelled"},
        ])
        self.assertEqual([i["status"] for i in items],
                         ["pending", "in_progress", "complete", "cancelled"])

    def test_unknown_status_degrades_to_pending(self):
        items = normalize_todos([{"content": "a", "status": "exploded"}])
        self.assertEqual(items[0]["status"], "pending")

    def test_empty_and_dirty_input_do_not_raise(self):
        self.assertEqual(normalize_todos(None), [])
        self.assertEqual(normalize_todos([None, "x", 1]), [])

    def test_plan_builder_coerces_dirty_status(self):
        plan = _build_plan_from_todos([{"content": "a", "status": "exploded"}])
        self.assertEqual(plan["steps"][0]["status"], "pending")


class FrontendContractTests(unittest.TestCase):
    """跨文件断言：前端 types.ts 的联合类型必须覆盖后端所有取值。"""

    @classmethod
    def setUpClass(cls):
        if not FRONTEND_TYPES.exists():
            raise unittest.SkipTest(f"frontend types not found: {FRONTEND_TYPES}")
        cls.source = FRONTEND_TYPES.read_text(encoding="utf-8")

    def _union(self, interface: str, field: str) -> str:
        match = re.search(
            rf"interface\s+{interface}\s*\{{[\s\S]*?{field}\s*:\s*([^;]+);",
            self.source,
        )
        if not match:
            self.fail(f"cannot parse {interface}.{field} from types.ts")
        return match.group(1)

    def test_phase_union_covers_backend_phases(self):
        union = self._union("SSEPhaseEvent", "phase")
        for phase in Phase:
            self.assertIn(f'"{phase.value}"', union, f"前端 phase 缺少 {phase.value}")

    def test_todo_status_union_covers_projection(self):
        union = self._union("TodoItem", "status")
        for value in set(TODO_STATUS_TO_FRONTEND.values()):
            self.assertIn(f'"{value}"', union, f"前端 todo status 缺少 {value}")

    def test_review_verdicts_have_frontend_counterpart(self):
        match = re.search(r"export\s+type\s+ReviewVerdict\s*=([\s\S]*?);", self.source)
        self.assertIsNotNone(match, "前端缺少 ReviewVerdict 类型")
        for verdict in ("satisfied", "needs_revision", "failed",
                        "max_iterations_reached", "grader_error"):
            self.assertIn(f'"{verdict}"', match.group(1), f"前端 ReviewVerdict 缺少 {verdict}")


class InterruptCoverageTests(unittest.TestCase):
    """审批策略只有一份真相：YAML 声明必须被主Agent 拦截。"""

    def test_all_declared_approval_tools_are_intercepted(self):
        from src.agent.config import INTERRUPT_ON_TOOLS
        from src.agent.subagents.loader import interrupt_coverage_gaps, load_subagent_configs

        gaps = interrupt_coverage_gaps(load_subagent_configs(), INTERRUPT_ON_TOOLS)
        self.assertEqual(
            gaps,
            [],
            f"这些工具在子Agent YAML 中声明需要审批，但主Agent 未拦截：{gaps}",
        )

    def test_gap_detection_reports_missing_tools(self):
        from src.agent.subagents.loader import interrupt_coverage_gaps

        configs = [{"interrupt_on": {"order_create": {}, "danger_delete": {}}}]
        self.assertEqual(
            interrupt_coverage_gaps(configs, {"order_create": {}}),
            ["danger_delete"],
        )

    def test_gap_detection_tolerates_empty_input(self):
        from src.agent.subagents.loader import interrupt_coverage_gaps

        self.assertEqual(interrupt_coverage_gaps([], None), [])
        self.assertEqual(interrupt_coverage_gaps([{"interrupt_on": None}], {}), [])


class RouteStatsTests(unittest.TestCase):
    def setUp(self):
        reset_route_stats()

    def tearDown(self):
        reset_route_stats()

    def test_rule_hit_does_not_count_as_model_call(self):
        policy = ReviewPolicy(load_harness_config())
        policy.start({"messages": [HumanMessage(content="你好")]})
        stats = route_stats()
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["model_calls"], 0)
        self.assertEqual(stats["breakdown"], {"rule": 1})

    def test_rule_hit_rate_is_reported(self):
        policy = ReviewPolicy(load_harness_config())
        for _ in range(3):
            policy.start({"messages": [HumanMessage(content="你好")]})
        stats = route_stats()
        self.assertEqual(stats["total"], 3)
        self.assertAlmostEqual(stats["rule_hit_rate"], 1.0)


if __name__ == "__main__":
    unittest.main()
