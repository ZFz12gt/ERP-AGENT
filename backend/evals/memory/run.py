"""记忆检索评测：量化"现在的二元组命中"在不同记忆规模下的实际水平。

不调模型，零成本，只测一件事：``read_memory`` 能不能把该找的记忆找回来。

三组对照：
  1. 现状上限 ``MEMORY_MAX_EPISODES=50``（写满 51 条就开始硬删最旧的）
  2. 放开到 500（模拟"加检索层"之前必须先解决的问题）
  3. 条数 50 / 200 / 500

指标：
  - recall@5 / recall@10：目标记忆有没有进前 K
  - MRR：首个命中的平均倒数排名
  - 被删：目标记忆已被淘汰硬删，任何检索算法都找不回来（召回天花板）
  - 看不见：条数没超上限但 retrieval 取不到 —— 应恒为 0，不为 0 就是 limit 回归

2026-11 实测结论：上限 50→200、keeper 显式传 limit 之后，50/200/500 条下
所以没再叠加 BM25 或语义索引层（加一层就要多维护一套索引与失效逻辑）。

查询分两类，分别暴露不同短板：
  - 直接型：查询里带唯一 ID（S037），考"能不能命中"
  - 口语型：只说城市+品类+交期+报价，不给 ID，考"能不能区分相似记忆"

用法：
  cd backend && .venv/Scripts/python.exe -m evals.memory.run
  .venv/Scripts/python.exe -m evals.memory.run --json
  .venv/Scripts/python.exe -m evals.memory.run --sizes 50,200,500 --caps 50,200,500
"""
import argparse
import dataclasses
import json
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from langgraph.store.memory import InMemoryStore

from src.agent.memory.config import DEFAULT_MEMORY_CONFIG
from src.agent.memory.keeper import MemoryKeeper

CATEGORIES = ["密封件", "轴承", "制动片", "滤芯", "火花塞", "链条", "油封", "弹簧"]
CITIES = ["苏州", "宁波", "无锡", "常州", "温州", "青岛", "天津", "合肥",
          "佛山", "东莞", "重庆", "西安", "长春", "洛阳", "株洲"]

PROD_DEFAULT_LIMIT = 100  # src/api_view/mongodb_store.py 的 search 默认 limit


class ProdLikeStore(InMemoryStore):
    """把 search 的默认 limit 对齐生产实现。

    ``MemoryKeeper`` 调 ``store.search(ns)`` 时不传 limit，所以实际可见条数取决于
    Store 的默认值：langgraph 自带 ``InMemoryStore`` 是 10，本项目自定义的
    ``MongoDBStore`` 是 100。不拉平就会测出一个与线上无关的结论。
    """

    def __init__(self, default_limit=PROD_DEFAULT_LIMIT, **kw):
        super().__init__(**kw)
        self._default_limit = default_limit

    def search(self, namespace_prefix, *, query=None, filter=None, limit=None,
               offset=0, refresh_ttl=None):
        return super().search(namespace_prefix, query=query, filter=filter,
                              limit=self._default_limit if limit is None else limit,
                              offset=offset)


def _supplier_fact(i):
    """生成一条供应商报价记忆（确定性，便于复现）。"""
    sid = f"S{i:03d}"
    cat = CATEGORIES[i % len(CATEGORIES)]
    city = CITIES[(i // len(CATEGORIES)) % len(CITIES)]
    price = 10 + (i * 13) % 90
    lead = 3 + (i * 5) % 21
    pay = 15 + (i * 7) % 45
    text = f"供应商{sid}（{city}，主营{cat}）报价{price}元/件，交期{lead}天，账期{pay}天。"
    return {"id": sid, "text": text, "city": city, "cat": cat,
            "price": price, "lead": lead, "pay": pay}


def _noise_fact(i):
    """与查询无关的噪声记忆：零件与约定，制造候选干扰。"""
    if i % 2 == 0:
        pid = f"P{i:03d}"
        return f"零件{pid}（{CATEGORIES[i % 8]}）上次采购{5 + i % 40}件，单价{10 + i % 70}元，用于{i % 6}号产线。"
    return f"与供应商S{(i * 3) % 200:03d}约定：单笔超过{5000 + i * 100}元需部门经理审批。"


def build_corpus(target_size):
    """返回 (episodes, supplier_facts)。episodes 总数 = target_size。"""
    n_sup = max(15, target_size * 2 // 3)
    n_noise = max(0, target_size - n_sup)
    sups = [_supplier_fact(i) for i in range(n_sup)]
    episodes = [s["text"] for s in sups] + [_noise_fact(i) for i in range(n_noise)]
    return episodes, sups


def build_queries(sups, per_type=15):
    """生成 (query, target_id) 列表：一半带 ID，一半只有属性。"""
    seen = {}
    for s in sups:
        key = (s["city"], s["cat"], s["lead"], s["price"])
        seen[key] = seen.get(key, 0) + 1

    direct, descr = [], []
    for s in sups:
        direct.append((f"{s['id']} 那家的报价、交期和账期分别是多少？", s["id"]))
        key = (s["city"], s["cat"], s["lead"], s["price"])
        if seen[key] == 1:  # 只在属性组合唯一时才做口语型查询，保证标注无歧义
            descr.append((
                f"{s['city']}那家做{s['cat']}的，交期{s['lead']}天、报价{s['price']}元的供应商，"
                f"账期是多少？", s["id"]))

    def spread(rows, k):
        if len(rows) <= k:
            return rows
        step = len(rows) / k
        return [rows[int(i * step)] for i in range(k)]

    return spread(direct, per_type) + spread(descr, per_type)


def evaluate(target_size, cap, store_limit):
    cfg = dataclasses.replace(DEFAULT_MEMORY_CONFIG, max_episodes=cap)
    store = ProdLikeStore(default_limit=store_limit)
    keeper = MemoryKeeper(store, f"recall-{target_size}-{cap}", cfg)

    episodes, sups = build_corpus(target_size)
    for idx, text in enumerate(episodes):
        keeper.add_episode(f"ep{idx:05d}", summary=text)

    # keeper 调 store.search 不带 limit：这里量的是“默认 limit”下的真实可见性
    alive = {str(e.get("summary") or "") for e in (keeper.all_episodes() or [])}
    # 绕过 limit 直接看 Store 里到底还剩多少，区分“被上限删掉”和“存着但检索看不到”
    from src.agent.memory import namespaces as ns
    stored = {str((getattr(it, "value", None) or {}).get("summary") or "")
              for it in store.search(ns.episodic_ns(keeper.user_id), limit=100000)}

    text_by_id = {s["id"]: s["text"] for s in sups}
    queries = build_queries(sups, 15)

    rows = []
    for query, target_id in queries:
        target = text_by_id[target_id]
        evicted = target not in alive
        hits = [] if evicted else [t for t, _ in keeper.search(query, k=10)]
        rank = hits.index(target) + 1 if target in hits else None
        rows.append({"query": query, "target": target_id, "evicted": evicted,
                     "trimmed": target not in stored,
                     "rank": rank, "kind": "direct" if target_id in query else "descr"})

    def agg(kind):
        sel = [r for r in rows if kind == "all" or r["kind"] == kind]
        n = len(sel) or 1
        return {
            "n": len(sel),
            "recall@5": round(sum(1 for r in sel if r["rank"] and r["rank"] <= 5) / n, 3),
            "recall@10": round(sum(1 for r in sel if r["rank"] and r["rank"] <= 10) / n, 3),
            "mrr": round(sum(1 / r["rank"] for r in sel if r["rank"]) / n, 3),
            "evicted": round(sum(1 for r in sel if r["evicted"]) / n, 3),
            "trimmed": round(sum(1 for r in sel if r["trimmed"]) / n, 3),
        }

    return {
        "target_size": target_size,
        "cap": cap,
        "store_limit": store_limit,
        "episodes_written": len(episodes),
        "episodes_stored": len(stored),
        "episodes_visible": len(alive),
        "candidates_scanned_per_query": len(alive),
        "all": agg("all"), "direct": agg("direct"), "descr": agg("descr"),
        "misses": [f"{r['target']}({r['kind']})" for r in rows if not r["rank"]][:10],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sizes", default="50,200,500")
    parser.add_argument("--caps", default=f"50,{DEFAULT_MEMORY_CONFIG.max_episodes},500")
    parser.add_argument("--per-type", type=int, default=15)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    sizes = [int(s) for s in args.sizes.split(",") if s.strip()]
    caps = [int(c) for c in args.caps.split(",") if c.strip()]
    combos = []
    for cap in caps:
        for lim in (PROD_DEFAULT_LIMIT, cap):          # 现状默认 100 vs 显式传满上限
            if lim not in [c[1] for c in combos if c[0] == cap]:
                combos.append((cap, lim))
    report = {"retriever": "MemoryKeeper.search（子串/二元组命中计数，非 BM25）",
              "runs": [evaluate(n, cap, lim) for cap, lim in combos for n in sizes]}

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print(f"检索实现：{report['retriever']}\n")
    header = (f"{'写入':>5} {'上限':>5} {'limit':>5} {'存活':>5} {'可见':>5} | "
              f"{'R@5':>5} {'R@10':>5} {'MRR':>5}"
              f" {'被删':>5} {'看不见':>6} | {'直接R@5':>7} {'口语R@5':>7}")
    print(header)
    print("-" * 100)
    for r in report["runs"]:
        a = r["all"]
        print(f"{r['episodes_written']:>5} {r['cap']:>5} {r['store_limit']:>5} "
              f"{r['episodes_stored']:>5} {r['episodes_visible']:>5} | "
              f"{a['recall@5']:>5.3f} {a['recall@10']:>5.3f} {a['mrr']:>5.3f} "
              f"{a['trimmed']:>5.2f} {a['evicted'] - a['trimmed']:>6.2f} | "
              f"{r['direct']['recall@5']:>7.3f} {r['descr']['recall@5']:>7.3f}")
        if r["misses"]:
            print(f"      未召回示例：{', '.join(r['misses'][:6])}")
    print("\nR@K = 目标记忆进前 K 的比例。")
    print("被删  = 目标超过 max_episodes 上限已被硬删（任何算法都找不回来）。")
    print("看不见 = 条数没超上限，但 keeper 取不到（说明它又依赖 Store 默认 limit 了）。")
    print("       keeper._episodic_entries 已显式传 limit，所以 limit=100 与 limit=上限 两组应该完全一致；")
    print("       不一致就是那条 bug 回潮了，拿这张表当回归用。")


if __name__ == "__main__":
    main()
