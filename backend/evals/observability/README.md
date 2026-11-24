# 可观测性数据采集（observability eval）

把 Langfuse 上的真实 trace 拉回本地，汇总成可引用的数字。**只读元数据，不涉及正文。**

## 三个脚本

| 文件 | 作用 |
|---|---|
| `collect.py` | 从 Langfuse 拉 observation（游标分页）→ 按 trace 汇总 → 写 `results/latest.json` |
| `drive_cases.py` | 向本地后端发 4 条真实对话（普通问答 / 查库存 / 多工具对比 / 触发审批），记录客户端侧时延与事件序列 |
| `demo_erp.py` | 假的 ERP（127.0.0.1:8081），只为让工具调用有真实返回；数据是内存里的两条零件 |

## 复现步骤

```bash
cd backend

# 1. 可选依赖 + .env（ERP_LANGFUSE_ENABLED=true 及 4 项 LANGFUSE_*/ERP_TRACE_HASH_KEY）
uv pip install -r requirements-observability.txt

# 2. 让工具链路通（无 Java ERP 时用假 ERP + 本地 MCP）
.venv/Scripts/python.exe evals/observability/demo_erp.py &
.venv/Scripts/python.exe -m src.mcp_server.server_main &

# 3. 起后端（MCP 要在后端之前就绪，工具列表缓存 5 分钟）
.venv/Scripts/python.exe -m uvicorn src.api_view.web_main:app --host 127.0.0.1 --port 8000

# 4. 发请求 + 拉数据
.venv/Scripts/python.exe -m evals.observability.drive_cases
.venv/Scripts/python.exe -m evals.observability.collect --hours 1
```

## 读结果

- `results/latest.json`：`summary`（总量/分位/状态分布）+ `traces`（每条对话的 span、工具、token、耗时占比）。
- 想核对「埋点是否忠实」，把 `traces[].tools` 与后端 `.data/state.json` 里对应 thread 的 `toolCalls` 对一遍。

## 注意

- 事件型 span（`request.first_token`、`request.lock_wait`、`memory.inject` 等）的耗时记在 `metadata.duration_ms`，span 自身 `latency` 是 0——`collect.py` 的 `ms()` 已处理。
- Langfuse 云端 v4.84 起 `/api/public/traces` 已下线（返回 410），读数据要走 `GET /api/public/v2/observations`；SDK 的 `api.observations.get_many()` 已适配。
- `demo_erp.py` 只是演示替身，**不是** ERP 行为规范，别拿它的返回结构当契约依据。
