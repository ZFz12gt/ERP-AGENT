"""Combine retained first runs; never imply they were a single run."""
import json
from pathlib import Path
from .run import summarize

def main():
    from datetime import date

    root=Path(__file__).parent/'results'
    batches={name:[json.loads(line) for line in (root/name/'results.jsonl').read_text(encoding='utf-8').splitlines()]
             for name in ('test-v1','extended-v1')}
    assert all(len(rows)==18 for rows in batches.values())
    rows=sum(batches.values(),[])
    summary=summarize(rows)
    components=json.loads((root/'component-v1.json').read_text(encoding='utf-8'))
    def fmt(c):
        bad = c['failures'] + c['errors']
        return f"{c['total']} 项全部通过" if not bad else f"{c['total']} 项中 {bad} 项失败"

    names={'lookup':'单价查询','calculation':'金额计算','stock':'库存不足','missing':'缺数量追问','approve':'允许工具创建','reject':'拒绝工具创建',
           'supplier':'零件关联供应商','sufficient':'库存充足','exact_stock':'库存刚好够用','zero_stock':'零库存','not_found':'零件不存在','multi_total':'多零件金额汇总'}
    lines=['# 扩展业务与组件评测报告','', f'日期：{date.today().isoformat()}。模型 {json.loads((root / "test-v1" / "manifest.json").read_text(encoding="utf-8"))["model"]}。保留两批各自首轮结果，没有重跑择优。',
           '',f"累计 {summary['overall']['passed']}/36 通过，覆盖12个场景/边界模板，每个3个参数变体；不是36种独立业务。真实模型、模拟ERP；其他运行范围见各批manifest。",
           '', '| 场景/边界 | 验收通过 |','|---|---:|']
    for kind,g in summary['categories'].items(): lines.append(f"| {names[kind]} | {g['passed']}/{g['total']} |")
    lines+=['','## 不同段落可使用的证据','',
            '1. 任务编排：36条业务自动验收用例、12个场景/边界分支；结果如上。不是线上成功率或优化提升。',
            '2. 工具控制：第一批3次授权后建单均仅写入1笔正确订单、3次拒绝均阻断写入；属于工具执行授权，不是ERP订单业务审批状态流转。样本仍少，不建议单写“阻断率100%”。',
            f"3. 沙箱与隔离：离线组件回归 {fmt(components['regression']['sandbox_and_isolation'])}；覆盖代理替换、健康检查重建、技能同步/恢复、路径安全、用户上下文和命名空间。使用FakeSandbox/FakeStore，不能写真实容器恢复耗时或并发承载能力。",
            f"4. 记忆：离线集成回归 {fmt(components['regression']['memory_integration'])}；覆盖跨线程刷新、用户隔离、偏好更新、抽取降级及注入限长。注入体积与记忆条数无关：",'',
            '| 记忆条数 | 原始摘要字符 | 实际注入字符 |','|---:|---:|---:|']
    for r in components['memory_scaling']:
        lines.append(f"| {r.get('episodes', r.get('records'))} | {r['raw_brief_characters']} | {r['injected_characters']} |")
    lines+=['','注入的是偏好字典 + 最近 N 条摘要，只跟注入窗口有关（这里是字符数，不是 Token），不随存储条数增长。',
            '5. 记忆检索：`evals/memory/run.py` 用 50/200/500 条合成记忆 + 30 条查询（一半只给属性、不给 ID）量 Recall@5。'
            '默认上限 200 下，50/200 条均为 1.000；500 条只保留 200 条（淘汰最旧 60%），R@5 落到 0.067 —— '
            '瓶颈是淘汰上限而不是检索算法；把上限放到 500 后 500 条 R@5 回到 1.000（MRR 0.983）。'
            '所以没再叠加 BM25 或语义索引层，要再扩就得改存储与淘汰策略。'
            '合成数据、小样本，不等于真实分布，也不能据此宣称“不会忘”。',
            '', '## 复现', '', '`python -m evals.business.run --extended --out <新的结果目录>`',
            '`python -m evals.business.component_metrics`', '`python -m evals.business.expanded_report`',
            '`python -m evals.memory.run`',
            '', '原始轨迹与数据分别保留于 test-v1、extended-v1。组件数据见component-v1.json。业务判定器测试不等于业务任务数量。',
            '', '## 仍存在的不足', '', '任务大多为明确指令的短链路；未覆盖复杂多轮和对抗指令。第一批人工核查发现工具授权与ERP审核的自然语言表述混淆，验收未对最终回复所有语句打分。组件测试不代表生产环境可靠性保证。']
    (root/'EXPANDED_REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
