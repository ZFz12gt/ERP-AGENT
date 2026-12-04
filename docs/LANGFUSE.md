# Langfuse 接入（可选）

默认关闭，缺少配置时业务照常执行。安装与配置：

```bash
cd backend
.venv/Scripts/python.exe -m pip install -r requirements-observability.txt   # WSL: .venv/bin/python
```

`backend/.env`（密钥不要提交）：

```dotenv
ERP_LANGFUSE_ENABLED=true
LANGFUSE_BASE_URL=https://us.cloud.langfuse.com
LANGFUSE_PUBLIC_KEY=...
LANGFUSE_SECRET_KEY=...
ERP_TRACE_HASH_KEY=本地随机长字符串      # 会话/用户 ID 的 HMAC 假名化
ERP_TRACE_ENVIRONMENT=development
ERP_TRACE_RELEASE=Git版本
ERP_LANGFUSE_DIRECT=false                # 仅当主机需绕过代理直连时开启
```

实现：`backend/src/agent/observability.py`。每次 stream/resume 一个根 span `erp.request`，
同一会话用 HMAC 后的 `session_id` 关联；模型/工具/子链路按回调 `run_id` 建父子关系。
只上报元数据，不上报任何输入输出正文。

## 采集内容

- 请求：锁等待、首个可见 token、结束状态（completed / interrupted / cancelled / failed）
- 模型：调用次数、token、耗时；工具：名称、耗时、错误标记
- 审查：路由决策、grader 起止
- 其他：`memory.inject` 注入字符数、`skills.catalog` 耗时、沙箱创建/认领/健康/恢复、HITL 中断/恢复

事件型 span（`request.first_token`、`memory.inject` 等）的耗时在 `metadata.duration_ms`，
span 自身 `latency` 为 0。

## 数据边界

- 自定义回调不转发输入输出、工具参数、错误正文、订单内容、记忆正文或文件内容；不要再叠加未脱敏的官方回调。
- 审批暂停是 `interrupted`，不是失败；完成也不等于业务验收通过。
- 工具错误识别覆盖异常、`ToolMessage` error、顶层 `code>=400`，不保证覆盖所有嵌套 ERP 错误。
- 未知价格不推算成本，不据 token 断言节省；遥测可能因断网/退出丢失，不能代替持久业务审计或权限校验。
- SDK 异步批量发送（`flush_at=20`、间隔 5s），退出最多等 3s flush；等待超时不代表线程被终止。

## 读数据与验证

Langfuse v4.84 起 `/api/public/traces` 已下线（410），改用 `GET /api/public/v2/observations`
按 `traceId` 分组；SDK 的 `api.observations.get_many()` 已适配。`metadata` 只在 `fields` 中显式
包含时返回，且混有 `scope.*` / `resourceAttributes.*`，统计前先过滤。

开发测试：`.venv/Scripts/python.exe -m unittest src.test.test_observability -q`。

采集脚本与实测数字见 `backend/evals/observability/`（用法见其 README），
结论见 [OBSERVABILITY_TRACE_DATA.md](OBSERVABILITY_TRACE_DATA.md)。
