# 可观测性数据采集

把 Langfuse 上的真实 trace 拉回本地汇总，只读元数据，不涉及正文。

| 脚本 | 作用 |
|---|---|
| `collect.py` | 拉 observation（游标分页）→ 按 trace 汇总 → 写 `results/latest.json` |
| `drive_cases.py` | 发 4 条真实对话（问答 / 查库存 / 多工具对比 / 触发审批），记录客户端时延与事件序列 |

假 ERP 已上提为仓库级 demo：仓库根的 `demo/mock_erp.py`（127.0.0.1:8081），
让工具调用有真实返回。

## 复现

```bash
cd backend
.venv/Scripts/python.exe -m pip install -r requirements-observability.txt
# .env: ERP_LANGFUSE_ENABLED=true + LANGFUSE_* + ERP_TRACE_HASH_KEY

cd .. && .venv/Scripts/python.exe demo/mock_erp.py &   # 假 ERP (8081)
cd backend
.venv/Scripts/python.exe -m src.mcp_server.server_main &
.venv/Scripts/python.exe -m uvicorn src.api_view.web_main:app --host 127.0.0.1 --port 8000

.venv/Scripts/python.exe -m evals.observability.drive_cases
.venv/Scripts/python.exe -m evals.observability.collect --minutes 15
```

## 读结果

`results/latest.json`：`summary`（总量/分位/状态分布/token/耗时占比）+ `traces`（每条对话的
span、工具、token）。

三份数据均随仓库发布（无正文、无密钥，只有元数据）：`latest.json`（一次采集）、
`two_runs.json`（复测对比）、`last_cases.json`（客户端侧时延与事件序列）。

注意：

- 事件型 span（`request.first_token`、`memory.inject` 等）耗时在 `metadata.duration_ms`，
  `latency` 为 0，`collect.py` 的 `ms()` 已处理
- Langfuse v4.84 起 `/api/public/traces` 下线（410），走 `GET /api/public/v2/observations`
- `demo_erp.py` 只是演示替身，不是 ERP 行为契约
