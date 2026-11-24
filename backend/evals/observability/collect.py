# -*- coding: utf-8 -*-
"""可观测性数据采集：从 Langfuse 拉回本地，汇总成可引用的数字。

只读元数据：不打印密钥、不打印对话正文。输出 JSON 不含 input/output 内容。

用法::

    cd backend
    .venv/Scripts/python.exe -m evals.observability.collect --hours 12

前提：``ERP_LANGFUSE_ENABLED=true`` 且 4 个 LANGFUSE_*/ERP_TRACE_HASH_KEY 已配置。
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

FIELDS = "core,basic,usage,io,metrics,metadata"
OUT = Path(__file__).parent / "results" / "latest.json"


def pct(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    k = max(0, min(len(vals) - 1, int(round(p / 100 * (len(vals) - 1)))))
    return round(vals[k], 1)


def ms(o):
    """事件型 span 的耗时记在 metadata.duration_ms（span 自身 latency 为 0）。"""
    meta = o.metadata if isinstance(o.metadata, dict) else {}
    if isinstance(meta.get("duration_ms"), (int, float)):
        return round(float(meta["duration_ms"]), 1)
    return round((o.latency or 0) * 1000, 1)


def ev_meta(o):
    meta = o.metadata if isinstance(o.metadata, dict) else {}
    return {k: v for k, v in meta.items()
            if not k.startswith(("scope.", "resourceAttributes.")) and k != "duration_ms"}


def fetch(client, hours, minutes=None):
    """取全部 observation（游标分页）。"""
    now = datetime.now(timezone.utc)
    rows, cursor = [], None
    for _ in range(20):
        page = client.api.observations.get_many(
            from_start_time=now - (timedelta(minutes=minutes) if minutes else timedelta(hours=hours)),
            to_start_time=now,
            fields=FIELDS, expand_metadata="true", limit=100, cursor=cursor,
        )
        rows.extend(page.data)
        cursor = getattr(page.meta, "cursor", None)
        if not page.data or not cursor:
            break
    return rows


def summarize(rows, cases=None):
    cases = cases or {}
    by_trace = defaultdict(list)
    for o in rows:
        by_trace[o.trace_id].append(o)

    traces = []
    for tid, items in by_trace.items():
        root = next((o for o in items if o.is_root_observation and o.name == "erp.request"), None)
        if root is None:
            continue
        meta = root.metadata if isinstance(root.metadata, dict) else {}
        gens = [o for o in items if o.type == "GENERATION"]
        tools = [o for o in items if o.type == "SPAN" and o.name.startswith("tool.")]
        spans = [o for o in items if o.type == "SPAN"
                 and not o.name.startswith("tool.") and o.name != "erp.request"]
        local = cases.get(meta.get("session_id", ""), {})
        root_ms = round(meta.get("duration_ms") or 0, 1)
        gen_ms = [ms(o) for o in gens]
        tool_names = [o.name for o in tools]
        traces.append({
            "trace_id": tid,
            "thread_id": local.get("thread_id"),
            "status": meta.get("status"),
            "duration_ms": root_ms,
            "client_total_ms": local.get("total_ms"),
            "transport_overhead_ms": (round(local["total_ms"] - root_ms, 1)
                                      if local.get("total_ms") else None),
            "observations": len(items),
            "generations": len(gens),
            "router_calls": sum(1 for o in gens if o.name == "model.router"),
            "models": sorted({o.model for o in gens if o.model}),
            "tools": tool_names,
            "duplicate_tools": {k: v for k, v in Counter(tool_names).items() if v > 1},
            "tool_ms": {o.name: ms(o) for o in tools},
            "first_token_ms": next((ms(o) for o in spans if o.name == "request.first_token"), None),
            "lock_wait_ms": next((ms(o) for o in spans if o.name == "request.lock_wait"), None),
            "model_time_ratio": round(sum(gen_ms) / root_ms, 3) if root_ms else None,
            "input_tokens": sum((o.usage_details or {}).get("input", 0) or 0 for o in gens),
            "output_tokens": sum((o.usage_details or {}).get("output", 0) or 0 for o in gens),
            "gen_ms": gen_ms,
            "events": {o.name: ev_meta(o) for o in spans if ev_meta(o)},
        })

    traces.sort(key=lambda t: t["thread_id"] or "")
    gen_all = [x for t in traces for x in t["gen_ms"]]
    tool_all = [x for t in traces for x in t["tool_ms"].values()]
    ttft_all = [t["first_token_ms"] for t in traces if t["first_token_ms"] is not None]
    io_empty = sum(1 for o in rows if not o.input and not o.output)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "summary": {
            "trace_count": len(traces),
            "status": dict(Counter(t["status"] for t in traces)),
            "observations": len(rows),
            "observation_names": dict(Counter(o.name for o in rows).most_common()),
            "model_calls": sum(t["generations"] for t in traces),
            "router_calls": sum(t["router_calls"] for t in traces),
            "tool_calls": sum(len(t["tools"]) for t in traces),
            "tool_calls_redundant": sum(sum(v - 1 for v in t["duplicate_tools"].values()) for t in traces),
            "input_tokens": sum(t["input_tokens"] for t in traces),
            "output_tokens": sum(t["output_tokens"] for t in traces),
            "root_ms": {"p50": pct([t["duration_ms"] for t in traces], 50),
                        "max": max((t["duration_ms"] for t in traces), default=None)},
            "model_call_ms": {"p50": pct(gen_all, 50), "p95": pct(gen_all, 95),
                              "max": max(gen_all, default=None)},
            "tool_ms": {"p50": pct(tool_all, 50), "max": max(tool_all, default=None)},
            "first_token_ms": {"p50": pct(ttft_all, 50), "max": max(ttft_all, default=None)},
            "model_time_ratio_p50": pct([t["model_time_ratio"] for t in traces], 50),
            "payload_empty_observations": io_empty,
            "environments": sorted({o.environment for o in rows if o.environment}),
        },
        "traces": traces,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=int, default=12)
    ap.add_argument("--minutes", type=int, default=None,
                    help="只看最近 N 分钟（优先于 --hours）")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    from src.agent import env_utils  # noqa: F401  (加载 backend/.env)
    from src.agent.observability import client, pseudonym
    from langfuse import Langfuse

    if client() is None:
        raise SystemExit("Langfuse 未启用：检查 ERP_LANGFUSE_ENABLED 与 4 项 LANGFUSE_*/ERP_TRACE_HASH_KEY")

    cases = {}
    driving = Path(__file__).parent / "results" / "last_cases.json"
    if driving.exists():
        for row in json.loads(driving.read_text(encoding="utf-8")):
            cases[pseudonym(row["thread_id"])] = row

    data = summarize(fetch(Langfuse(), args.hours, args.minutes), cases)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(data["summary"], ensure_ascii=False, indent=2))
    print("saved", args.out)


if __name__ == "__main__":
    main()
