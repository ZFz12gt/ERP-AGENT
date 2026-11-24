# 可观测性实测数据（真实 trace）

日期：2026-11-24　环境：`development`　模型：本地 `deepseek-v4.1-flash`（OpenAI 兼容端点）
采集：`backend/evals/observability/collect.py`　原始数据：`backend/evals/observability/results/`

> 运行条件：真实模型 + 真实 Agent 组装 + 真实 MCP/SSE 工具链路；ERP 用本地 mock（`demo_erp.py`），
> MongoDB 缺失走本地存储回退，Docker 缺失沙箱回退 LocalShell。
> **口径**：这是「真实模型 + 模拟 ERP」的链路数据，不是生产 SLO，也不是验收成功率。

## 一、两轮对照（同一组 4 个请求）

第二轮前修掉了 `review.decision` 按步重复上报的问题（见第四节第 5 条）。模型本身有随机性，两轮的模型调用数一致（22），
但工具重试次数不同，所以只看结构与计数差异，不要把耗时差当成回归。

| 指标 | 修复前 | 修复后 |
|---|---:|---:|
| Trace 数 | 4（completed 3 / interrupted 1） | 4（completed 3 / interrupted 1） |
| Observation 数 | 350 | **278（-20.6%）** |
| `review.decision` span | 73 | **6（-91.8%）** |
| 模型调用 | 22（`model.call` 20 + `model.router` 2） | 22（20 + 2） |
| 工具 span | 19（含 8 次重复执行） | 14（含 5 次重复执行） |
| Token（入/出） | 206,420 / 6,977 | 198,237 / 7,113 |
| 云端 input/output 为空的 observation | 350 / 350 | **278 / 278** |

两轮都没出现 `failed` 状态；`interrupted` 均来自审批中断。

## 二、耗时结构（修复后一轮）

| 指标 | p50 | p95 | max |
|---|---:|---:|---:|
| 根 span `erp.request`（端到端） | 25,167 ms | — | 39,633 ms |
| 单次模型调用 `model.call` | 3,168 ms | 6,627 ms | 8,248 ms |
| 首个 token（`request.first_token`） | 3,136 ms | — | 8,279 ms |
| 工具调用 span | 819 ms | — | 986 ms |

**模型时间占根 span 比例：p50 = 90%**（单条 79.9%~93.8%）。
客户端总耗时与服务端根 span 差 22 / 15 / 34 / 17 ms——传输与框架开销可以忽略。

结论：耗时几乎全在模型调用。要提速只能减轮数（工具循环）或减 prompt，不是优化工具/传输。

## 三、逐条 trace（修复后）

| thread | 请求 | 状态 | 根 span | 模型 | 路由 | 工具 span | 入/出 token |
|---|---|---|---:|---:|---:|---:|---:|
| t-obs-1 | 自我介绍 | completed | 5,916 ms | 3 | 1 | 0 | 13,697 / 388 |
| t-obs-2 | 查火花塞价格与库存 | completed | 25,167 ms | 7 | 1 | 3 | 56,997 / 2,263 |
| t-obs-3 | 对比两家供应商（表格） | completed | 39,633 ms | 8 | 0 | 10 | 87,635 / 2,805 |
| t-obs-4 | 创建采购订单 | **interrupted** | 14,687 ms | 4 | 0 | 1 | 39,908 / 1,657 |

每条 trace 稳定出现的 span：`agent.step`、`skills.catalog`、`sandbox.health`、`memory.refresh`、
`memory.inject`、`request.lock_wait`、`review.decision`、`request.first_token`；命中评审另有
`grader.start`/`grader.end`，命中审批另有 `hitl.interrupt`。

`memory.inject` 的 `characters` 把注入成本量化了：首轮 9 字符，有历史情节后 167 字符。

## 四、五个可以用数据说话的结论

**1. 埋点是忠实的，能逐条对账。**
工具 span 19 个 vs 后端会话里 `toolCalls` 记录 20 个，差的正是被审批拦下的 `order_create`——
没执行就没有 span。埋点没多记，也没漏记。

**2.「只传元数据」是可验证的，不是口头承诺。**
两轮共 628 条 observation 的 `input`/`output` 全为空，同时结构完整（模型名、token、工具名、父子关系都在）。

**3. 本地模型会重复发同一批工具调用。**
t-obs-3 有 5~8 个工具各被调用 2 次，表现为同一毫秒启动的成对 span。这不是埋点重复——会话消息里
`toolCalls` 确实也是两份，属模型行为，直接浪费 token 和轮数。**只有按 run 拆开看 span 才发现得了**，
只看总耗时看不出来。

**4. HITL 中断被记成「失败」，语义不对（已修）。**
t-obs-4 根 span 是 `interrupted`（正确），但 `agent.step` 的 `failed=true`——中断在链路里以异常形式
抛出，被当成错误。审批暂停不是失败，这会污染错误率统计。
修法：`MetadataCallback.end()` 增加 `error` 参数，沿 MRO 识别 `GraphBubbleUp` / `GraphInterrupt`
（LangGraph 用异常做控制流）：命中时 `failed=False` 并额外写 `metadata.interrupted=true`，
其余异常照旧计 `failed=true`。修在 `backend/src/agent/observability.py`，
回归用例 `test_observability.py::test_graph_interrupt_is_not_failure`。

修复后同一条建单请求的实测结果（50 条 observation）：

```
root status : interrupted
agent.step  failed=False  interrupted=True   ← 审批暂停，不再计错误
agent.step  failed=True   interrupted=None   ← 沙箱不可用（无 Docker），真异常照旧暴露
```

**5. 同一个评审决策被按图步数重复上报（已修）。**
`event("review.decision")` 原本在签名去重之前调用，一个决策随每个 `values` 块重复上报：
4 条对话的真实决策只有 5 个，span 却有 73 个（12 倍虚增）。把 `event()` 移到去重之后，降到 6 个，
observation 总量同步降 20.6%。修在 `backend/src/api_view/api/chat.py`。

## 五、接入时踩到的两个真问题

- **Langfuse 云端 v4.84 起 `/api/public/traces` 已下线**（410 Gone）。读数据必须走
  `GET /api/public/v2/observations` 并按 `traceId` 分组；SDK 的 `api.observations.get_many()` 已适配。
- **事件型 span 的耗时不在 `latency` 里**。项目自己的 `event()` 把耗时写进 `metadata.duration_ms`，
  直接读 `latency` 会得到 0，「首个 token 3.1s」这种数字会变成 0。已封装进 `collect.py: ms()`。

另外：`metadata` 只有在 `fields` 里显式包含 `metadata` 时才返回，且会混入 SDK 的
`scope.*` / `resourceAttributes.*` 字段，做统计时要先过滤。

## 六、如何复现

```bash
cd backend
.venv/Scripts/python.exe evals/observability/demo_erp.py &
.venv/Scripts/python.exe -m src.mcp_server.server_main &
.venv/Scripts/python.exe -m uvicorn src.api_view.web_main:app --port 8000
.venv/Scripts/python.exe -m evals.observability.drive_cases
.venv/Scripts/python.exe -m evals.observability.collect --minutes 15
```

详见 `backend/evals/observability/README.md`。
