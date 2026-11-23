"""Skills 值不值得做渐进披露：用一组任务量出准确率与 prompt 预算。

两个对照臂（同一批任务、同一个模型）：
  full   —— 系统提示里塞进全部技能正文（旧做法）
  index  —— 只给技能目录元数据，按需 read_skill（现在做法）

指标：选中正确技能的比例、系统提示字符数、单次耗时、token 使用量。
判定不依赖 LLM：任务期望的技能名必须出现在回答里；负例不得点名任何技能。

用法:
  cd backend && python -m evals.skills.run                # 静态预算 + 全部任务
  python -m evals.skills.run --budget-only               # 只算 prompt 预算，不花钱
  python -m evals.skills.run --limit 3 --json            # 小样本快速验证
"""
import argparse
import json
import time
from pathlib import Path

from src.agent.progressive_skills import SkillCatalog, GUIDANCE

SKILLS_DIR = Path(__file__).resolve().parents[2] / "src" / "skills"

# (任务描述, 期望技能 ⊆ 或 None 表示不需要技能, 分组)。
# 期望写元组表示两个技能都算对（任务本身就该选它们之一）。
TASKS = [
    # --- web-scraper：拿网页→结构化 ---
    ("把 https://example.com/quote 这个报价页面抓下来，表格要结构化", "web-scraper", "web-scraper"),
    ("帮我把供应商官网上的价格表抓成 JSON", "web-scraper", "web-scraper"),
    ("这个页面的正文和所有链接都抓取下来，存成文件", "web-scraper", "web-scraper"),
    ("抓一下 https://example.com/spec 这个规格页面的表格", "web-scraper", "web-scraper"),
    ("抓取网页内容，标题、正文、表格都要就要", "web-scraper", "web-scraper"),
    # --- web-content-fetcher：网页→markdown ---
    ("这个供应商页面太长了，先转成 markdown 我再读", "web-content-fetcher", "web-content-fetcher"),
    ("把这篇网页正文转成 markdown，去掉导航和广告", "web-content-fetcher", "web-content-fetcher"),
    ("这个 HTML 页面帮我转成干净的 markdown 文本", "web-content-fetcher", "web-content-fetcher"),
    ("网页内容转成 markdown，保留表格和标题层级", "web-content-fetcher", "web-content-fetcher"),
    # --- price-comparison：比价 ---
    ("比较这三家供应商这周的报价，谁最便宜", "price-comparison", "price-comparison"),
    ("火花塞在三家供应商的价格差多少", "price-comparison", "price-comparison"),
    ("同一型号比一下各家的含税单价", "price-comparison", "price-comparison"),
    ("帮我做个报价对比，按总价排序", "price-comparison", "price-comparison"),
    ("多家报价谁更有优势，单价和账期一起看", "price-comparison", "price-comparison"),
    # --- supplier-analysis：供应商健康度 ---
    ("这两家占了我 80% 的采购额，有什么风险", "supplier-analysis", "supplier-analysis"),
    ("分析一下这家供应商的信用评级和供货能力", "supplier-analysis", "supplier-analysis"),
    ("我们供应商的集中度怎么样，需要分散吗", "supplier-analysis", "supplier-analysis"),
    ("供应商合格率和交货准时率帮我分析下", "supplier-analysis", "supplier-analysis"),
    ("这家供应商能不能长期合作，评估一下", "supplier-analysis", "supplier-analysis"),
    # --- inventory-optimizer：库存 ---
    ("库存周转天数 90 天太高了，给个补货建议", "inventory-optimizer", "inventory-optimizer"),
    ("这些零件的安全库存应该设多少", "inventory-optimizer", "inventory-optimizer"),
    ("哪些物料快缺货了，建议补多少", "inventory-optimizer", "inventory-optimizer"),
    ("呆滞库存怎么处理，给个优化方案", "inventory-optimizer", "inventory-optimizer"),
    ("按销量算一下补货点", "inventory-optimizer", "inventory-optimizer"),
    # --- report-generator：成文成报告 ---
    ("出个月度采购报告，要有图表", "report-generator", "report-generator"),
    ("帮我把这份分析生成一份 markdown 报告", "report-generator", "report-generator"),
    ("导出一份 HTML 采购汇总报告", "report-generator", "report-generator"),
    ("把这周的采购情况写成周报", "report-generator", "report-generator"),
    ("生成一份带表格的供应商月度评估报告文件", "report-generator", "report-generator"),
    # --- procurement-analysis：结构/趋势 ---
    ("和上季度比一下采购品类结构变化", "procurement-analysis", "procurement-analysis"),
    ("今年的采购金额趋势怎么样", "procurement-analysis", "procurement-analysis"),
    ("各品类的采购占比是多少", "procurement-analysis", "procurement-analysis"),
    ("分析一下采购成本的月度波动", "procurement-analysis", "procurement-analysis"),
    ("从零部件维度拆一下采购金额", "procurement-analysis", "procurement-analysis"),
    # --- supplier-price-urls：地址清单 ---
    ("我们常看的供应商报价页都有哪些地址", "supplier-price-urls", "supplier-price-urls"),
    ("之前记录的报价页 URL 列表给我", "supplier-price-urls", "supplier-price-urls"),
    ("哪些供应商有公开报价页地址", "supplier-price-urls", "supplier-price-urls"),
    # --- 负例：不该调任何技能 ---
    ("今天天气怎么样", None, "负例"),
    ("把 12 加 30 算一下", None, "负例"),
    ("帮我创建一个采购订单", None, "负例"),
    ("这个订单审批到哪一步了", None, "负例"),
    ("你好，你是谁", None, "负例"),
    ("火花塞的零件编号是多少", None, "负例"),
    ("把库存数量改成 100", None, "负例"),
    ("把上面的数据画成柱状图", None, "负例"),
    ("谢谢，没别的事了", None, "负例"),
]

ANSWER_PROMPT = (
    "你是采购助手的路由器。只输出一行 JSON：{\"skill\": \"<技能名或 none>\"}。\n"
    "可用技能名必须来自系统提示；不需要技能时输出 {\"skill\": \"none\"}。不要解释。"
)

ARM_PROMPTS = {
    "full": "以下是全部技能的完整说明：\n\n{bodies}",
    "index": GUIDANCE + "\n\n" + "以下是技能目录：\n\n{catalog}",
}


def skill_bodies(catalog: SkillCatalog) -> str:
    chunks = []
    for entry in catalog.entries():
        try:
            text, _ = catalog.read(entry["id"])
        except Exception:
            continue
        chunks.append(f"### {entry['name']}\n{text}")
    return "\n\n".join(chunks)


def build_prompt(arm: str, catalog: SkillCatalog, entries) -> str:
    if arm == "full":
        return ARM_PROMPTS["full"].format(bodies=skill_bodies(catalog))
    catalog_text = "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
    return ARM_PROMPTS["index"].format(catalog=catalog_text)


def parse_skill(answer: str) -> str | None:
    """从回答里取技能名；容忍模型加了解释或代码围栏。"""
    text = answer.strip().replace("```json", "```").strip("`").strip()
    for candidate in (text, text.splitlines()[0] if text else ""):
        try:
            data = json.loads(candidate)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("skill"), str):
            value = data["skill"].strip()
            return None if value.lower() in ("none", "", "null") else value
    return None


def judge(expected, picked: str | None) -> bool:
    """expected 可以是单个技能名或元组（任一命中即算对）。"""
    if expected is None:
        return picked is None
    if picked is None:
        return False
    options = (expected,) if isinstance(expected, str) else tuple(expected)
    low = picked.lower()
    return any(option.lower() in low or low in option.lower() for option in options)


def budget(catalog: SkillCatalog, entries) -> dict:
    """完全不花 API 额度的静态预算：三种注入方式的系统提示大小。"""
    rows = []
    for entry in entries:
        try:
            text, _ = catalog.read(entry["id"])
        except Exception:
            continue
        try:
            catalog.runtime(entry["id"])
            has_runtime = True
        except ValueError:
            has_runtime = False
        rows.append({"skill": entry["name"], "runnable": has_runtime,
                     "chars": len(text)})
    full = sum(r["chars"] for r in rows) + len(GUIDANCE)
    catalog_text = "\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
    return {
        "skills": len(rows),
        "runnable": sum(1 for r in rows if r["runnable"]),
        "full_chars": full,
        "index_chars": len(GUIDANCE) + len(catalog_text),
        "index_plus_one_avg": int(len(GUIDANCE) + len(catalog_text)
                                  + (sum(r["chars"] for r in rows) / max(len(rows), 1))),
        "per_skill": sorted(rows, key=lambda r: -r["chars"]),
    }


def group_scores(results: list[dict]) -> dict:
    """按分组（技能名 / 负例）统计通过数，看得出哪类题最弱。"""
    groups: dict[str, list[int]] = {}
    for row in results:
        bucket = groups.setdefault(row["note"], [0, 0])
        bucket[0] += 1 if row["ok"] else 0
        bucket[1] += 1
    return {name: (passed, total) for name, (passed, total) in groups.items()}


def build_llm(args):
    """默认用项目 DeepSeek 配置；传 --base-url 时改用任意 OpenAI 兼容端点。"""
    if not args.base_url:
        from src.agent.config import LLM_API_KEY, get_llm
        if not LLM_API_KEY:
            print("DEEPSEEK_API_KEY 为空：先填 backend/.env，或用 --base-url 指向 OpenAI 兼容端点")
            raise SystemExit(2)
        return get_llm(thinking=False, max_tokens=64)

    from langchain_openai import ChatOpenAI
    if not args.model:
        print("--base-url 需要同时指定 --model")
        raise SystemExit(2)
    return ChatOpenAI(
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key or "local",
        temperature=0,
        max_tokens=64,
        timeout=120,
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="渐进披露对照实验")
    parser.add_argument("--budget-only", action="store_true", help="只算静态预算")
    parser.add_argument("--limit", type=int, default=len(TASKS), help="只跑前 N 条任务")
    parser.add_argument("--json", action="store_true", help="机器可读输出")
    parser.add_argument("--base-url", help="OpenAI 兼容端点地址（含 /v1）")
    parser.add_argument("--model", help="端点上的模型名")
    parser.add_argument("--api-key", default="local", help="本地端点通常任意，默认 local")
    args = parser.parse_args(argv)

    catalog = SkillCatalog(SKILLS_DIR)
    entries = catalog.entries()
    report = {"budget": budget(catalog, entries), "arms": {}}

    if args.budget_only:
        print(json.dumps(report["budget"], ensure_ascii=False, indent=2) if args.json
              else format_budget(report["budget"]))
        return 0

    llm = build_llm(args)

    for arm in ("full", "index"):
        system = build_prompt(arm, catalog, entries)
        results = []
        for task, expected, note in TASKS[:args.limit]:
            started = time.monotonic()
            try:
                reply = llm.invoke([("system", system), ("human", task + "\n\n" + ANSWER_PROMPT)])
                answer = reply.content if isinstance(reply.content, str) else str(reply.content)
                picked = parse_skill(answer)
                tokens = (getattr(reply, "usage_metadata", None) or {}).get("total_tokens")
                ok, error = judge(expected, picked), None
            except Exception as exc:  # 单条失败不能毁掉整轮实验
                picked, tokens, ok, error = None, None, False, f"{type(exc).__name__}: {exc}"
            results.append({"task": task, "note": note, "expected": expected, "picked": picked,
                            "ok": ok, "error": error, "tokens": tokens,
                            "ms": int((time.monotonic() - started) * 1000)})
        report["arms"][arm] = {
            "system_chars": len(system),
            "passed": sum(1 for r in results if r["ok"]),
            "total": len(results),
            "tokens": sum(r["tokens"] or 0 for r in results),
            "ms": sum(r["ms"] for r in results),
            "groups": group_scores(results),
            "results": results,
        }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(format_budget(report["budget"]))
        print()
        for arm, data in report["arms"].items():
            print(f"{arm:6s} {data['passed']}/{data['total']} 正确  "
                  f"system={data['system_chars']} 字符  tokens={data['tokens']}  {data['ms']}ms")
            for group, (passed, total) in data["groups"].items():
                mark = "" if passed == total else "  ←"
                print(f"         {group:24s} {passed}/{total}{mark}")
        print()
        misses = [(arm, r) for arm, d in report["arms"].items() for r in d["results"] if not r["ok"]]
        for arm, row in misses:
            print(f"MISS {arm}: {row['note']} 期望={row['expected']} 实得={row['picked']} {row['error'] or ''}")
    return 0


def format_budget(data: dict) -> str:
    lines = [
        f"技能 {data['skills']} 个（其中 {data['runnable']} 个声明了可执行入口）",
        f"全量注入 system prompt : {data['full_chars']:>7} 字符",
        f"只注入目录            : {data['index_chars']:>7} 字符"
        f"  (省 {100 - data['index_chars'] * 100 // max(data['full_chars'], 1)}%)",
        f"目录 + 读一个技能     : {data['index_plus_one_avg']:>7} 字符（均值）",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
