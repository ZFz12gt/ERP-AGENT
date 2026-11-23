"""Skill 自检：把"skill 是文档"变成"skill 是受检产物"。

检查项：
  1. frontmatter 必填字段（name/description）齐全，name 不重复
  2. runtime 块可解析，声明的 entry 真实存在且位于技能目录内
  3. 正文引用的本地文件（*.py / *.md / ...）在该技能目录内存在
  4. 正文写的绝对路径 /skills/<...> 能落到真实文件（改目录时会静默失效的那类坏引用）

用法:  cd backend && python -m evals.skills.lint [--json]
退出码 1 表示有问题，可直接进 CI。
"""
import argparse
import json
import re
import sys
from pathlib import Path, PurePosixPath

from src.agent.progressive_skills import (
    ARTIFACT_PREFIXES,
    SkillCatalog,
    frontmatter,
    metadata,
    runtime_spec,
    safe_relative,
)

SKILLS_DIR = Path(__file__).resolve().parents[2] / "src" / "skills"
FILE_REF = re.compile(r"[A-Za-z0-9_./-]+\.(?:py|md|txt|json|csv|ya?ml|sh)")
ABS_SKILL_REF = re.compile(r"/skills/([A-Za-z0-9_./-]+)")
FENCE = re.compile(r"```.*?```", re.S)
SPAN = re.compile(r"`[^`\n]+`")


def code_only(body: str) -> str:
    """只看代码片段：正文叙述里的 robots.txt 之类不是文件引用。"""
    return "\n".join(FENCE.findall(body) + SPAN.findall(body))


def lint_skill(root: Path, doc: Path) -> list[str]:
    """返回该 skill 的问题列表；空列表表示通过。"""
    problems = []
    raw = doc.read_text(encoding="utf-8")
    header, _, body = raw.partition("\n---\n")
    meta = metadata(header + "\n---", doc.parent.name)
    if meta["name"] == doc.parent.name and "name" not in frontmatter(header + "\n---"):
        problems.append("frontmatter 缺少 name")
    if meta["description"].startswith("未提供用途说明"):
        problems.append("frontmatter 缺少 description")

    try:
        spec = runtime_spec(header + "\n---")
    except ValueError as exc:
        problems.append(f"runtime 声明非法: {exc}")
        spec = None
    if spec is not None:
        try:
            entry = safe_relative(spec["entry"])
            target = doc.parent / entry
            if not target.is_file() or target.is_symlink():
                problems.append(f"runtime.entry 不存在或不是普通文件: {entry}")
            if target.is_file() and target.suffix == ".py":
                if "argparse" in target.read_text(encoding="utf-8", errors="replace"):
                    for name in spec["params"]:
                        flag = "--" + name.replace("_", "-")
                        if flag not in target.read_text(encoding="utf-8", errors="replace"):
                            problems.append(f"参数 {name} 声明了但脚本没有 {flag}")
        except ValueError as exc:
            problems.append(f"runtime.entry 非法: {exc}")

    for ref in sorted(set(FILE_REF.findall(code_only(body)))):
        if ref.startswith(ARTIFACT_PREFIXES) or ref.startswith(("/tmp/", "/workspace/", "/skills/")):
            continue
        candidates = [doc.parent / ref, doc.parent / PurePosixPath(ref).name, root / ref]
        if not any(c.is_file() for c in candidates):
            problems.append(f"正文引用了不存在的文件: {ref}")

    for ref in sorted(set(ABS_SKILL_REF.findall(body))):
        if not (root / ref.rstrip("/")).exists():
            problems.append(f"正文引用了不存在的沙箱路径: /skills/{ref}")
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Skill 目录自检")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--root", default=str(SKILLS_DIR), help="skills 根目录")
    args = parser.parse_args(argv)

    root = Path(args.root)
    catalog = SkillCatalog(root)
    entries = catalog.entries()

    names = {}
    for entry in entries:
        names.setdefault(entry["name"], []).append(entry["id"])
    duplicates = {n: ids for n, ids in names.items() if len(ids) > 1}

    report = {}
    for entry in entries:
        doc = root / entry["id"][len("builtin/"):]
        problems = lint_skill(root, doc)
        if entry["name"] in duplicates:
            problems.insert(0, f"name 重复: {entry['name']}")
        # 静态检查只看声明本身，不依赖当前环境能不能执行。
        try:
            catalog.runtime(entry["id"])
            has_runtime = True
        except ValueError:
            has_runtime = False
        report[entry["id"]] = {"runnable": has_runtime, "problems": problems}

    failed = {k: v for k, v in report.items() if v["problems"]}
    total = len(report)
    runnable = sum(1 for v in report.values() if v["runnable"])

    if args.json:
        print(json.dumps({"total": total, "runnable": runnable, "failed": failed}, ensure_ascii=False, indent=2))
    else:
        for skill_id, item in report.items():
            flag = "OK  " if not item["problems"] else "FAIL"
            kind = "runtime" if item["runnable"] else "prose  "
            print(f"{flag} {kind} {skill_id}")
            for problem in item["problems"]:
                print(f"       - {problem}")
                print(f"\n{total - len(failed)}/{total} skills 通过，{runnable} 个声明了可执行入口")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
