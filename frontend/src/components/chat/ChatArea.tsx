"use client";

import { useState } from "react";
import { ChatMessage, InterruptData, TodoItem, ReviewOutcome } from "@/lib/types";
import MessageList from "./MessageList";
import WelcomeScreen from "./WelcomeScreen";
import InputBar from "./InputBar";
import ThinkingIndicator from "./ThinkingIndicator";
import TodoListPanel from "./TodoListPanel";
import HarnessPhaseBar from "./HarnessPhaseBar";
import ToolCallToggle from "@/components/common/ToolCallToggle";
import InterruptBanner from "@/components/interrupt/InterruptBanner";

interface Props {
  messages: ChatMessage[];
  streaming: boolean;
  thinking: boolean;
  interrupted: boolean;
  interruptData: InterruptData | null;
  todoItems: TodoItem[];
  todoVisible: boolean;
  pendingQueue: string[];
  phase: string;
  phaseLabel: string;
  reviewResult: ReviewOutcome | null;
  onSend: (msg: string) => void;
  onSupplement: (text: string) => void;
  onApprove: () => void;
  onReject: () => void;
}

export default function ChatArea({
  messages,
  streaming,
  thinking,
  interrupted,
  interruptData,
  todoItems,
  todoVisible,
  pendingQueue,
  phase,
  phaseLabel,
  reviewResult,
  onSend,
  onSupplement,
  onApprove,
  onReject,
}: Props) {
  const [showToolCalls, setShowToolCalls] = useState(true);
  const hasMessages = messages.length > 0;

  return (
    <main className="flex-1 flex flex-col h-screen bg-gray-50/50 min-w-0">
      {/* 顶部工具栏 */}
      {hasMessages && (
        <div className="flex items-center justify-between px-6 py-2 border-b border-gray-100 bg-white/80 backdrop-blur-sm">
          <span className="text-xs text-gray-400">DeepAgent 智能助手</span>
          <div className="flex items-center gap-2">
            <ToolCallToggle show={showToolCalls} onToggle={setShowToolCalls} />
          </div>
        </div>
      )}

      {/* TODO 任务列表 - 最顶层悬浮（在 main 层级，不被任何父级影响） */}
      <TodoListPanel items={todoItems} visible={todoVisible} />

      {/* Harness 阶段指示器 */}
      <HarnessPhaseBar
        phase={phase}
        phaseLabel={phaseLabel}
        visible={streaming || phase === "result" || phase === "done"}
      />

      {/* 消息区域 / 欢迎页 */}
      {hasMessages ? (
        <MessageList
          messages={messages}
          streaming={streaming}
          showToolCalls={showToolCalls}
        />
      ) : (
        <WelcomeScreen onPromptClick={onSend} />
      )}

      {/* 评审结果徽章（助手消息下方） */}
      {reviewResult && (
        <div className="px-6 pb-2 -mt-2">
          <div
            className={`inline-flex items-start gap-1.5 px-2.5 py-1.5 rounded-lg border text-xs ${
              reviewResult.verdict === "satisfied"
                ? "bg-green-50 border-green-200 text-green-700"
                : "bg-amber-50 border-amber-200 text-amber-700"
            }`}
          >
            <span className="whitespace-pre-wrap">
              {reviewResult.verdict === "satisfied"
                ? "✅ 已通过评审"
                : `⚠️ 未通过：${reviewResult.explanation || reviewResult.verdict}`}
            </span>
          </div>
        </div>
      )}

      {/* 深度思考动画 */}
      {thinking && <ThinkingIndicator visible={thinking} />}

      {/* 中断交互区 */}
      {interrupted && interruptData && (
        <InterruptBanner
          data={interruptData}
          onSupplement={onSupplement}
          onApprove={onApprove}
          onReject={onReject}
        />
      )}

      {/* 输入区 */}
      <InputBar onSend={onSend} disabled={streaming} queued={pendingQueue.length} />
    </main>
  );
}
