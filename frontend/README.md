# 前端（Next.js 16 + React 19 + TailwindCSS 4）

ERP 智能采购助手的 Web 端：SSE 流式对话、阶段条、TodoList、工具调用展示、HITL 审批/补充信息、会话历史。

## 运行

```bash
cd frontend
npm install
npm run dev      # http://localhost:3000
npm run build && npm run start
```

后端地址写死在 `src/lib/api.ts`（`http://localhost:8000/api`），启动前确认后端与 MCP Server 已就绪。

## 目录

```
src/
├─ app/                 # App Router
├─ components/
│  ├─ chat/             # MessageList / MessageBubble / StreamingText / ToolCallDisplay
│  │                    # HarnessPhaseBar / TodoListPanel / ThinkingIndicator / InputBar
│  ├─ interrupt/        # ApprovalCard / SupplementForm / InterruptBanner
│  ├─ sidebar/          # 历史列表、搜索、新建会话
│  └─ common/
├─ hooks/               # useChat（SSE 事件归并）/ useSSE / useHistory
└─ lib/                 # api.ts / sse-parser.ts / types.ts
```

## 协议

`POST /api/chat/stream` 返回 `text/event-stream`，事件：
`thinking`、`token`、`phase`、`todo_update`、`tool_start`、`tool_args`、`tool_result`、
`tool_end`、`review_result`、`interrupt`、`done`、`error`。
中断恢复走 `POST /api/chat/{thread_id}/resume`（`{resume: {decisions: [...]}}`），
中断状态可查 `GET /api/chat/{thread_id}/state`。

> Turbopack 不支持指向项目目录外的 `node_modules` 软链接，请在 `frontend/` 内独立安装依赖。
