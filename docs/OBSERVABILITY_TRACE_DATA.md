# 可观测性实测数据（真实 trace）

采集日期：2026-11-24　环境：`development`　模型：本地 `deepseek-v4.1-flash`（OpenAI 兼容端点）
脚本：`backend/evals/observability/collect.py`　原始数据：`backend/evals/observability/results/latest.json`

> 条件：真实模型 + 真实 Agent 组装 + 真实 MCP/SSE 工具链路；ERP 用 `demo_erp.py`
> 本地 mock，Docker 缺失时沙箱回退 LocalShell。
> **口径**：真实模型 + 模拟 ERP 的链路数据，不是生产 SLO，也不是验收成功率。
> 采集后代码有改动（记忆参数、审查细节），未重跑，数字仅代表该次运行。

## 汇总（4 条请求）

| 指标 | 值 |
|---|---:|
| Trace / 状态 | 4（completed 3、interrupted 1） |
| Observation | 278 |
| 模型调用 | 22（`model.call` 20 + `model.router` 2） |
| 工具调用 | 14（其中 5 次重复执行） |
| Token（入/出） | 198,237 / 7,113 |
| 根 span `erp.request` | p50 25,167 ms，max 39,633 ms |
| 单次模型调用 | p50 3,168 ms，p95 6,627 ms，max 8,248 ms |
| 首个 token | p50 3,136 ms，max 8,279 ms |
| 工具 span | p50 819 ms，max 986 ms |
| 模型耗时占根 span | p50 90%（单条 79.9%~93.8%） |
| 云端 input/output 为空的 observation | 278 / 278 |

客户端总耗时与服务端根 span 差 15~34 ms，传输与框架开销可忽略。

## 逐条 trace

| thread | 请求 | 状态 | 根 span | 模型 | 路由 | 工具 | 入/出 token |
|---|---|---|---:|---:|---:|---:|---:|
| t-obs-1 | 自我介绍 | completed | 5,916 ms | 3 | 1 | 0 | 13,697 / 388 |
| t-obs-2 | 查火花塞价格与库存 | completed | 25,167 ms | 7 | 1 | 3 | 56,997 / 2,263 |
| t-obs-3 | 对比两家供应商（表格） | completed | 39,633 ms | 8 | 0 | 10 | 87,635 / 2,805 |
| t-obs-4 | 创建采购订单 | interrupted | 14,687 ms | 4 | 0 | 1 | 39,908 / 1,657 |

稳定出现的 span：`agent.step`、`skills.catalog`、`sandbox.health`、`memory.refresh`、
`memory.inject`、`request.lock_wait`、`review.decision`、`request.first_token`；
命中评审另有 `grader.start/end`，命中审批另有 `hitl.interrupt`。
`memory.inject.characters` 把注入成本量化：首轮 9 字符，有历史情节后 167 字符。

## 结论

1. **埋点可对账**：工具 span 19 个 vs 后端展示消息里的 `toolCalls` 20 个，差的是被审批拦下的
   `order_create`——没执行就没有 span。
2. **只传元数据可验证**：278 条 observation 的 `input`/`output` 全为空，模型名、token、工具名、
   父子关系都在。
3. **耗时几乎全在模型**（p50 90%）。要提速应减轮数或减 prompt，不是优化工具/传输。
4. **本地模型会重复发同一批工具调用**：t-obs-3 有 5 个工具各调用 2 次，会话消息里也是两份，
   属模型行为，浪费 token 与轮数；只有按 run 拆 span 才看得出来。
5. 两个已修问题：审批中断曾被记成 `failed`（LangGraph 用异常做控制流，现识别
   `GraphBubbleUp`/`GraphInterrupt` 记为 `interrupted`）；`review.decision` 曾在签名去重前上报，
   同一决策按图步重复计数。

## 复现

```bash
cd backend
.venv/Scripts/python.exe ../demo/mock_erp.py &   # 假 ERP (8081)
.venv/Scripts/python.exe -m src.mcp_server.server_main &
.venv/Scripts/python.exe -m uvicorn src.api_view.web_main:app --port 8000
.venv/Scripts/python.exe -m evals.observability.drive_cases
.venv/Scripts/python.exe -m evals.observability.collect --minutes 15
```

详见 `backend/evals/observability/README.md`。
