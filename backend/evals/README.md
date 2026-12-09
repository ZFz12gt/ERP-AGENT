# 评测（evals）

四组评测脚本 + 原始数据。README 里的每个数字都能在这里对应的 `results/` 里核对，
不是手填的表格。

| 目录 | 测什么 | 成本 | 详细说明 |
|---|---|---|---|
| `business/` | 业务任务验收：18 条正式用例 + 18 条扩展，判 `==` 字段 / ERP 事件 / HITL 中断 / 订单状态 | 真实模型 Key（约 100 万 input token / 批） | [business/README.md](business/README.md) |
| `skills/` | 技能渐进披露：`full`（塞全部正文）vs `index`（只给目录）的准确率、prompt 字符数、token | `--budget-only` 零成本；跑任务需 Key | 见 `skills/run.py` docstring |
| `memory/` | 记忆检索：不同记忆规模下 `read_memory` 的 recall@5 / recall@10 / MRR | **零成本**，纯检索计算 | 见 `memory/run.py` docstring |
| `observability/` | 从 Langfuse 拉 trace 汇总时延/状态/工具分布 | 需要本地 Langfuse + 真实对话 | [observability/README.md](observability/README.md) |
| `reports/` | 人工精编的报告（README 链接的就是这里） | — | — |

## 数据在哪

`results/` 下的数据文件**随仓库发布**（体积小、已脱敏）：

```
business/results/
├─ test-v1/          dataset.json · manifest.json · results.jsonl · summary.json
├─ extended-v1/      同上
└─ component-v1.json 分项指标
memory/results/recall-report.json
observability/results/latest.json · last_cases.json · two_runs.json
```

`results/*.md` 不入库：那是脚本原样产出的报告，`reports/` 下有人工精编版（数据一致、行文不同）。

已脱敏：无密钥、无内网地址、无真实供应商/客户数据；`user_id` 只有 `obs-1..3`，
`thread_id` 只有 `t-obs-*`，ERP 全是内存/假数据。

## 复现

```bash
cd backend

# 业务验收（要 Key，输出目录必须不存在，避免覆盖首轮结果）
.venv/Scripts/python.exe -m evals.business.run --dev --out /tmp/dev-new
.venv/Scripts/python.exe -m evals.business.run --out /tmp/test-v1
.venv/Scripts/python.exe -m evals.business.run --extended --out /tmp/extended-v1

# 从已入库数据重新生成报告（零成本，读 results/*/results.jsonl）
.venv/Scripts/python.exe -m evals.business.report             # → test-v1/REPORT.md
.venv/Scripts/python.exe -m evals.business.expanded_report    # → EXPANDED_REPORT.md
.venv/Scripts/python.exe -m evals.business.component_metrics  # → component-v1.json

# 记忆检索（零成本）
.venv/Scripts/python.exe -m evals.memory.run --json           # → memory/results/recall-report.json
.venv/Scripts/python.exe -m evals.memory.run --sizes 50,200,500 --caps 50,200,500

# Skills：先静态预算，再决定要不要花钱跑任务
.venv/Scripts/python.exe -m evals.skills.lint
.venv/Scripts/python.exe -m evals.skills.run --budget-only
```

## 读数时的边界

- `manifest.json` 记录了 Git 基线、数据集与脚本哈希、环境差异；脱离它单独看 `results.jsonl` 会失去可比性
- 业务验收是「真实模型 + 模拟 ERP + 替身 Store/Checkpoint/执行环境」，不等于生产成功率
- 18 条是 6 类模板的数字变体，不是 18 种独立业务；小样本 P95 不是线上 SLO
- 单臂、单轮、无「优化前后提升」结论；缺 usage 的请求不能按零成本算
- 不改生产行为去凑分数，也不删失败样本
