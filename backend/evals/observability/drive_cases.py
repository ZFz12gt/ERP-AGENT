# -*- coding: utf-8 -*-
"""向本地后端发一组真实对话，记录客户端侧时延与事件序列。

事件序列只记 event 名（不落 body），时间戳用于和云端根 span 对账。
输出: results/last_cases.json（collect.py 用它把 trace 对回具体对话）
"""
import json
import time
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000/api/chat"

CASES = [
    ("obs-1", "t-obs-1", "你好，用一句话介绍你能做什么"),
    ("obs-2", "t-obs-2", "查一下火花塞的采购价和库存，如果低于安全库存告诉我差多少"),
    ("obs-3", "t-obs-3", "对比华信汽配和恒达摩擦材料的信用评级与供货能力，用表格输出"),
    ("obs-2", "t-obs-4", "帮我创建一个采购订单：orderNumber PO-TRACE-001，采购火花塞 100 个，单价 12.5"),
]


def run_case(user_id, thread_id, message):
    payload = {"message": message, "user_id": user_id,
               "username": f"用户{user_id}", "thread_id": thread_id}
    started = time.perf_counter()
    first_token_at = None
    events, status, chars = {}, "cancelled", 0
    error = None
    try:
        with httpx.Client(timeout=300) as c:
            with c.stream("POST", BASE + "/stream", json=payload) as r:
                r.raise_for_status()
                current = None
                for line in r.iter_lines():
                    if line.startswith("event:"):
                        current = line[6:].strip()
                        events[current] = events.get(current, 0) + 1
                        if current == "token" and first_token_at is None:
                            first_token_at = time.perf_counter() - started
                        if current == "error":
                            status = "failed"
                        if current == "interrupt":
                            status = "interrupted"
                        if current == "done" and status not in ("failed", "interrupted"):
                            status = "completed"
                    elif line.startswith("data:") and current == "token":
                        chars += len(line[5:])
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"[:200]
        status = "failed"
    total = time.perf_counter() - started
    return {
        "user_id": user_id, "thread_id": thread_id, "message": message,
        "status": status, "error": error,
        "first_token_ms": round(first_token_at * 1000, 1) if first_token_at else None,
        "total_ms": round(total * 1000, 1),
        "token_chars": chars,
        "event_counts": events,
    }


def main():
    out = []
    for i, (u, t, m) in enumerate(CASES, 1):
        row = run_case(u, t, m)
        out.append(row)
        print(json.dumps({k: row[k] for k in ("thread_id", "status", "first_token_ms",
                                              "total_ms", "token_chars")},
                         ensure_ascii=False), flush=True)
    path = Path(__file__).parent / "results" / "last_cases.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved", path)


if __name__ == "__main__":
    main()
