"""Prompt-boundary and real graph tests; no external API / Docker required."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from pydantic import Field
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain.agents import create_agent

from src.agent.progressive_skills import (
    SkillCatalog, ProgressiveSkillsMiddleware, attach_to_subagents, SLOT,
    safe_relative, metadata, CATALOG_LIMIT, DOCUMENT_LIMIT,
)


class RecordingModel(FakeMessagesListChatModel):
    seen: list = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(messages)
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class ProgressiveSkillsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.directory = self.root / "采购 技能" / "报价"
        self.directory.mkdir(parents=True)
        self.doc = self.directory / "SKILL.md"
        self.doc.write_text("---\nname: quote\ndescription: Compare quotes\n---\nBODY_MARKER\nRead references/cost.txt only if needed.", encoding="utf-8")
        (self.directory / "references").mkdir()
        (self.directory / "references/cost.txt").write_text("RESOURCE_MARKER", encoding="utf-8")
        self.catalog = SkillCatalog(self.root, sandbox=True)
        self.id = "builtin/采购 技能/报价/SKILL.md"
        self.tools = {t.name: t for t in self.catalog.tools()}

    def call(self, name, args):
        return json.loads(self.tools[name].invoke(args))

    def test_index_is_metadata_only(self):
        self.assertIn("Compare quotes", self.catalog.index())
        self.assertNotIn("BODY_MARKER", self.catalog.index())
        self.assertNotIn("RESOURCE_MARKER", self.catalog.index())

    def test_selected_instruction_complete_and_resource_lazy(self):
        r = self.call("read_skill", {"skill_id": self.id})
        self.assertTrue(r["complete"])
        self.assertIn("BODY_MARKER", r["content"])
        self.assertNotIn("RESOURCE_MARKER", r["content"])
        self.assertIn("采购 技能", r["execution_path"])
        resource = self.call("read_skill_resource", {"skill_id": self.id, "path": "references/cost.txt"})
        self.assertEqual(resource["content"], "RESOURCE_MARKER")

    def test_pagination_and_invalid_ranges(self):
        a = self.call("read_skill_resource", {"skill_id": self.id, "path": "references/cost.txt", "max_chars": 5})
        b = self.call("read_skill_resource", {"skill_id": self.id, "path": "references/cost.txt", "offset": a["next_offset"]})
        self.assertEqual(a["content"]+b["content"], "RESOURCE_MARKER")
        self.assertFalse(self.call("list_skills", {"offset": -1})["success"])

    def test_paths_traversal_secrets_and_unknown(self):
        for path in ("../SKILL.md", "/etc/passwd", "a//b", "a/./b", "x\\y", "C:/file", ".env", "secret.key", "credentials.json"):
            with self.subTest(path=path):
                self.assertFalse(self.call("read_skill_resource", {"skill_id": self.id, "path": path})["success"])
        self.assertFalse(self.call("read_skill", {"skill_id": "builtin/../secret.md"})["success"])

    def test_symlink_outside_root(self):
        outside = self.root / "outside.txt"
        outside.write_text("SECRET")
        (self.directory / "escape.txt").symlink_to(outside)
        self.assertFalse(self.call("read_skill_resource", {"skill_id": self.id, "path": "escape.txt"})["success"])

    def test_nested_skill_boundary(self):
        nested = self.directory / "nested"
        nested.mkdir()
        (nested/"SKILL.md").write_text("body")
        self.assertFalse(self.call("read_skill_resource", {"skill_id": self.id, "path": "nested/SKILL.md"})["success"])

    def test_unknown_origin_is_rejected(self):
        # 只有仓库里的 builtin 技能；不存在从 Store 装载的第二个来源。
        self.assertFalse(self.call("read_skill", {"skill_id": "user/my-skill/SKILL.md"})["success"])
        self.assertFalse(self.call("read_skill", {"skill_id": "custom/x/SKILL.md"})["success"])
        self.assertNotIn("user/", self.catalog.index())

    def test_no_frontmatter_body_leak_and_legacy_files(self):
        self.doc.write_text("BODY_MARKER", encoding="utf-8")
        (self.root/"reference.md").write_text("UNRELATED_BODY")
        (self.root/"legacy.md").write_text("---\nname: old\ndescription: legacy skill\n---\nLEGACY_BODY")
        index = self.catalog.index()
        self.assertNotIn("BODY_MARKER", index)
        self.assertNotIn("UNRELATED_BODY", index)
        self.assertNotIn("LEGACY_BODY", index)
        self.assertIn("legacy skill", index)
        self.assertFalse(self.call("read_skill", {"skill_id": "builtin/reference.md"})["success"])

    def test_oversized_document_fails_not_silent_truncation(self):
        self.doc.write_text("x"*(DOCUMENT_LIMIT+1))
        self.assertFalse(self.call("read_skill", {"skill_id": self.id})["success"])
        self.assertNotIn(self.id, self.catalog.index())

    def test_middleware_preserves_blocks_and_does_not_accumulate(self):
        request = Mock()
        request.system_message = SystemMessage(content=[{"type": "text", "text": "HEADER "+SLOT}, {"type": "text", "text": "OTHER"}])
        request.override.side_effect = lambda **kwargs: kwargs
        middleware = ProgressiveSkillsMiddleware(self.catalog)
        a = middleware.refresh(request)["system_message"]
        b = middleware.refresh(request)["system_message"]
        self.assertEqual(a.content, b.content)
        self.assertIn("OTHER", str(a.content))
        self.assertNotIn("BODY_MARKER", str(a.content))

    def test_real_graph_three_levels(self):
        model = RecordingModel(responses=[
            AIMessage(content="", tool_calls=[{"name": "read_skill", "args": {"skill_id": self.id}, "id": "s1"}]),
            AIMessage(content="", tool_calls=[{"name": "read_skill_resource", "args": {"skill_id": self.id, "path": "references/cost.txt"}, "id": "s2"}]),
            AIMessage(content="done"),
        ])
        graph = create_agent(model=model, tools=list(self.tools.values()), system_prompt=SLOT,
                             middleware=[ProgressiveSkillsMiddleware(self.catalog)])
        graph.invoke({"messages": [HumanMessage(content="use quote skill")]})
        self.assertNotIn("BODY_MARKER", str(model.seen[0]))
        self.assertIn("BODY_MARKER", str(model.seen[1]))
        self.assertNotIn("RESOURCE_MARKER", str(model.seen[1]))
        self.assertIn("RESOURCE_MARKER", str(model.seen[2]))

    def test_async_real_graph(self):
        model = RecordingModel(responses=[AIMessage(content="done")])
        graph = create_agent(model=model, tools=list(self.tools.values()), system_prompt=SLOT,
                             middleware=[ProgressiveSkillsMiddleware(self.catalog)])
        result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="hello")]}))
        self.assertEqual(result["messages"][-1].content, "done")

    def test_subagent_wiring(self):
        specs = [{"name": "worker", "system_prompt": "work", "tools": []}]
        attach_to_subagents(specs, self.catalog, list(self.tools.values()))
        self.assertIn(SLOT, specs[0]["system_prompt"])
        self.assertEqual(len(specs[0]["tools"]), 4)
        self.assertIsInstance(specs[0]["middleware"][0], ProgressiveSkillsMiddleware)

    def runnable(self, calls, entry="run.py", runtime="  entry: run.py\n  timeout: 30\n"):
        """把一个 skill 改成声明了 runtime 的可执行技能，并返回它自己的工具表。"""
        self.doc.write_text(
            "---\nname: quote\ndescription: Compare quotes\nruntime:\n" + runtime +
            "  params:\n    url: {type: string, required: true}\n"
            "    limit: {type: integer, default: 5}\n"
            "    verbose: {type: boolean}\n"
            "  artifacts:\n    - /output/out.json\n---\nBODY_MARKER",
            encoding="utf-8")
        if entry:
            (self.directory / entry).write_text("print('x')", encoding="utf-8")
        def executor(argv, timeout):
            calls.append((argv, timeout))
            return 0, "ok-output"
        catalog = SkillCatalog(self.root, sandbox=False, executor=executor)
        return {t.name: t for t in catalog.tools()}

    def test_run_skill_passes_declared_params_only(self):
        calls = []
        tools = self.runnable(calls)
        r = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {"url": "https://x/quote"}}))
        self.assertTrue(r["success"])
        self.assertEqual(r["exit_code"], 0)
        self.assertEqual(r["entry"], "run.py")
        self.assertEqual(len(r["artifacts"]), 1)
        argv, timeout = calls[0]
        self.assertEqual(timeout, 30)
        self.assertEqual(argv[0], "python")
        self.assertTrue(argv[1].endswith("run.py"))
        self.assertEqual(argv[2:], ["--url", "https://x/quote", "--limit", "5"])

    def test_run_skill_rejects_bad_params_and_unknown_skills(self):
        calls = []
        tools = self.runnable(calls)
        missing = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {}}))
        self.assertFalse(missing["success"])
        self.assertIn("url", missing["error"])
        unknown = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {"url": "u", "evil": 1}}))
        self.assertFalse(unknown["success"])
        wrong_type = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {"url": "u", "limit": "5; rm -rf /"}}))
        self.assertFalse(wrong_type["success"])
        self.assertEqual(calls, [])  # 校验失败时绝不执行

    def test_run_skill_never_escapes_skill_directory(self):
        calls = []
        tools = self.runnable(calls, entry=None, runtime="  entry: ../evil.py\n")
        r = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {"url": "u"}}))
        self.assertFalse(r["success"])
        self.assertEqual(calls, [])

    def test_run_skill_real_local_process(self):
        """真实子进程：证明按声明传参能跑通，产物落到映射后的目录。"""
        import subprocess, sys
        self.doc.write_text(
            "---\nname: quote\ndescription: Compare quotes\nruntime:\n  entry: echo.py\n"
            "  params:\n    msg: {type: string, required: true}\n"
            "    out: {type: string, default: /output/result.json}\n"
            "  artifacts:\n    - /output/result.json\n---\nBODY",
            encoding="utf-8")
        (self.directory / "echo.py").write_text(
            "import argparse, json, pathlib\n"
            "p = argparse.ArgumentParser()\n"
            "p.add_argument('--msg')\n"
            "p.add_argument('--out', default='/output/result.json')\n"
            "a = p.parse_args()\n"
            "pathlib.Path(a.out).write_text(json.dumps({'msg': a.msg}), encoding='utf-8')\n"
            "print('wrote', a.out)\n",
            encoding="utf-8")

        def executor(argv, timeout):
            proc = subprocess.run([sys.executable, *argv[1:]], capture_output=True,
                                  text=True, timeout=timeout)
            return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

        catalog = SkillCatalog(self.root, sandbox=False, executor=executor)
        tools = {t.name: t for t in catalog.tools()}
        r = json.loads(tools["run_skill"].invoke({"skill_id": self.id, "params": {"msg": "hello"}}))
        self.assertTrue(r["success"], r)
        self.assertEqual(len(r["artifacts"]), 1)
        written = Path(r["artifacts"][0])
        self.assertTrue(written.is_file())
        self.assertEqual(json.loads(written.read_text(encoding="utf-8"))["msg"], "hello")

    def test_run_skill_requires_runtime_and_executor(self):
        # 没有 runtime 的技能不进可执行集，也不允许执行。
        self.assertNotIn("runnable", {e["id"]: e for e in self.catalog.entries()}[self.id])
        self.assertFalse(json.loads(self.tools["run_skill"].invoke(
            {"skill_id": self.id, "params": {}}))["success"])
        # 声明了 runtime 但没注入 executor：目录不标 runnable，执行器回“改用 read_skill”。
        self.runnable([])
        self.assertNotIn("runnable", {e["id"]: e for e in self.catalog.entries()}[self.id])
        no_exec = json.loads(self.tools["run_skill"].invoke({"skill_id": self.id, "params": {"url": "u"}}))
        self.assertFalse(no_exec["success"])
        self.assertIn("read_skill", no_exec["error"])

    def test_real_deepagent_delegation(self):
        from deepagents import create_deep_agent
        from deepagents.backends import StateBackend
        child = RecordingModel(responses=[
            AIMessage(content="", tool_calls=[{"name": "read_skill", "args": {"skill_id": self.id}, "id": "read-child"}]),
            AIMessage(content="child done"),
        ])
        parent = RecordingModel(responses=[
            AIMessage(content="", tool_calls=[{"name": "task", "args": {"description": "Compare quotes", "subagent_type": "worker"}, "id": "delegate"}]),
            AIMessage(content="done"),
        ])
        specs = [{"name": "worker", "description": "Compare quotes", "system_prompt": "work", "tools": [], "model": child}]
        attach_to_subagents(specs, self.catalog, list(self.tools.values()))
        graph = create_deep_agent(model=parent, tools=list(self.tools.values()),
            system_prompt=SLOT, subagents=specs, skills=None,
            backend=StateBackend(),
            middleware=[ProgressiveSkillsMiddleware(self.catalog)])
        result = graph.invoke({"messages": [HumanMessage(content="delegate comparison")]})
        self.assertEqual(result["messages"][-1].content, "done")
        self.assertEqual(len(child.seen), 2)
        self.assertIn("Compare quotes", str(child.seen[0]))
        self.assertNotIn("BODY_MARKER", str(child.seen[0]))
        self.assertIn("BODY_MARKER", str(child.seen[1]))
        self.assertNotIn("BODY_MARKER", str(parent.seen))


if __name__ == "__main__":
    unittest.main()
