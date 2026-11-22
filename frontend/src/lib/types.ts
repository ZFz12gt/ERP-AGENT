// ===== SSE 事件类型 =====
export interface SSETokenEvent {
  type: "token";
  content: string;
  source: "main" | "analyst" | "order";
}

export interface SSEToolStartEvent {
  type: "tool_start";
  name: string;
  id: string;
}

export interface SSEToolArgsEvent {
  type: "tool_args";
  args: string;
}

export interface SSEToolResultEvent {
  type: "tool_result";
  name: string;
  content: string;
}

export interface SSEToolEndEvent {
  type: "tool_end";
  id: string;
}

export interface SSEInterruptEvent {
  type: "interrupt";
  interrupt_type: "hitl_approval" | "order_info_supplement";
  data: InterruptData;
}

export interface SSEDoneEvent {
  type: "done";
  thread_id: string;
  interrupted: boolean;
}

export interface SSEThinkingEvent {
  type: "thinking";
  status: "start" | "end";
}

export interface SSETodoUpdateEvent {
  type: "todo_update";
  phase?: string;
  todos?: { id: string; content: string; status: string }[];
  status_change?: string;
  // legacy fields
  tool?: string;
  args?: string;
  result?: string;
}

export interface SSEPhaseEvent {
  type: "phase";
  // 后端终态发 "result"；"done" 保留用于兼容旧数据/前端本地终态
  phase: "thinking" | "planning" | "executing" | "reviewing" | "result" | "done";
  label: string;
}

// 评审器（RubricMiddleware grader）的结构化判定
export type ReviewVerdict =
  | "satisfied"
  | "needs_revision"
  | "failed"
  | "max_iterations_reached"
  | "grader_error";

export interface ReviewOutcome {
  verdict: ReviewVerdict;
  explanation: string;
  /** 逐条评审标准判定（后端为 list[dict]，结构不固定） */
  criteria: Record<string, unknown>[];
  iteration: number;
}

export interface SSEReviewResultEvent extends ReviewOutcome {
  type: "review_result";
}

export interface SSEErrorEvent {
  type: "error";
  message: string;
}

export type SSEEvent =
  | SSETokenEvent
  | SSEToolStartEvent
  | SSEToolArgsEvent
  | SSEToolResultEvent
  | SSEToolEndEvent
  | SSEInterruptEvent
  | SSEDoneEvent
  | SSEThinkingEvent
  | SSETodoUpdateEvent
  | SSEPhaseEvent
  | SSEReviewResultEvent
  | SSEErrorEvent;

// ===== 中断数据 =====
export interface InterruptData {
  interrupt_type: string;
  // order_info_supplement
  extracted_data?: Record<string, unknown>;
  missing_fields?: string[];
  message?: string;
  // hitl_approval
  order_data?: Record<string, unknown>;
  // action_requests 拍平后的列表（后端 chat.py 提供）；多工具审批时用它渲染
  approvals?: ApprovalRequest[];
  tool_name?: string;
  tool_args?: Record<string, unknown>;
}

// 单个待审批的工具调用（由后端 action_requests 拍平而来）
export interface ApprovalRequest {
  tool_name: string;
  args: Record<string, unknown>;
}

// ===== 消息类型 =====
export interface ToolCallInfo {
  id: string;
  name: string;
  args: string;
  result?: string;
  status: "running" | "done" | "error";
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  source?: string;
  toolCalls?: ToolCallInfo[];
  timestamp: number;
}

// ===== TODO 任务列表 =====
export interface TodoItem {
  id: string;
  content: string;
  // 后端已归一为 complete（见 useChat.toTodoStatus）
  status: "pending" | "in_progress" | "complete" | "cancelled";
}

export interface TodoState {
  items: TodoItem[];
  visible: boolean;
}

// ===== 会话历史 =====
export interface Conversation {
  thread_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

// ===== 请求/响应 =====
export interface ChatRequest {
  message: string;
  thread_id: string;
  user_id: string;
  username: string;
}

export interface ResumeRequest {
  thread_id: string;
  resume_data: Record<string, unknown>;
}

// ===== 功能卡片 =====
export interface CapabilityCard {
  icon: string;
  title: string;
  description: string;
  prompt: string;
}
