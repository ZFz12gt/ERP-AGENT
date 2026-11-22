# 前端（Next.js 16 + React 19 + TailwindCSS 4）

ERP 智能采购助手的前端：SSE 流式对话、HITL 审批/补充信息交互、会话历史与工具调用展示。

## 启动

```bash
cd frontend
npm install     # 或 npm ci
npm run dev     # http://localhost:3000
```

后端 API 默认位于 `http://localhost:8000/api`（见 `src/lib/api.ts`），启动前请确认：

1. MongoDB 已运行；
2. MCP Server 已启动（端口 9000）；
3. FastAPI 后端已启动（端口 8000）。

## 目录结构

```
src/
├── app/                 # App Router（layout / page / globals.css）
├── components/
│   ├── chat/            # 对话区：消息、输入栏、流式文本、工具调用、TodoList、阶段条
│   ├── interrupt/       # HITL 中断卡片：订单审批、补充信息表单
│   ├── sidebar/         # 侧边栏：新建会话、搜索、历史列表
│   └── common/          # 通用组件
├── hooks/               # useChat / useSSE / useHistory
└── lib/                 # api.ts（请求封装）、sse-parser.ts（SSE 解析）、types.ts
```

## 与后端的协议

`POST /api/chat/stream` 返回 `text/event-stream`，事件类型：
`thinking`、`token`、`phase`、`todo_update`、`tool_start`、`tool_args`、`tool_result`、`tool_end`、`interrupt`、`done`。
中断恢复使用 `POST /api/chat/{thread_id}/resume`。

## 构建

```bash
npm run build
npm run start
```

> 注意：Turbopack 不支持指向项目目录之外的 `node_modules` 软链接，请在 `frontend/` 内独立安装依赖。
