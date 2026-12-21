import { useEffect, useRef, useState } from "react";
import type { SignalName } from "../../../shared/api/client";
import {
  DEFAULT_FOLLOW_ACTIONS,
  LEVEL_ACTIONS,
  type ChatMessage,
  type LevelAction,
  type LevelKey,
} from "../services/chat";
import type { GlossaryTerm } from "../services/noteModel";
import { NoteMarkdown } from "./NoteMarkdown";

interface ChatMessageItemProps {
  message: ChatMessage;
  isLatestPet: boolean;
  runId?: string | null;
  glossary?: GlossaryTerm[];
  onFeedback: (message: ChatMessage, signal: SignalName) => void;
  onLevelAction: (message: ChatMessage, action: LevelAction) => void;
  onRetell: (message: ChatMessage) => void;
  onPractice: (message: ChatMessage) => void;
}

const COLLAPSED_LINES = 7;

export function ChatMessageItem({ message, isLatestPet, runId, glossary, onFeedback, onLevelAction, onRetell, onPractice }: ChatMessageItemProps) {
  const textRef = useRef<HTMLDivElement | null>(null);
  const [collapsed, setCollapsed] = useState(true);
  const [overflow, setOverflow] = useState(false);

  const displayText = message.bubbleLabel ?? message.text;
  const levelKey = message.level as LevelKey | "";
  const actions = levelKey && levelKey in LEVEL_ACTIONS ? LEVEL_ACTIONS[levelKey] : DEFAULT_FOLLOW_ACTIONS;

  useEffect(() => {
    const node = textRef.current;
    if (!node) return;
    // Measure the unclamped full height once per text change; the overflow
    // verdict must not depend on the current collapsed state, otherwise the
    // toggle disappears after expanding and the message can never be folded.
    const wasClamped = node.classList.contains("clamped");
    node.classList.remove("clamped");
    const fullHeight = node.scrollHeight;
    if (wasClamped) node.classList.add("clamped");
    const style = getComputedStyle(node);
    const fontSize = parseFloat(style.fontSize) || 13;
    const lineHeight = parseFloat(style.lineHeight) || fontSize * 1.68;
    setOverflow(fullHeight > COLLAPSED_LINES * lineHeight + 4);
  }, [displayText]);

  const showActions =
    message.role === "pet" &&
    isLatestPet &&
    !message.pending &&
    !message.error &&
    message.grounded &&
    !message.greeting;

  const handleAction = (action: LevelAction) => {
    if (action.feedback) {
      onFeedback(message, action.feedback);
    } else {
      onLevelAction(message, action);
    }
  };

  return (
    <div className={`msg ${message.role}${message.error ? " error" : ""}`}>
      {message.meta ? <small>{message.meta}</small> : null}
      {message.role === "user" && message.image ? (
        <img className="msg-shot" src={message.image} alt="你圈选的截图" />
      ) : null}
      {message.pending && !message.text ? (
        <span className="typing">小页正在想…</span>
      ) : (
        <div
          ref={textRef}
          className={`msg-text${collapsed ? " clamped" : ""}`}
          style={collapsed ? { WebkitLineClamp: String(COLLAPSED_LINES) } : undefined}
        >
          <NoteMarkdown markdown={displayText} runId={runId} glossary={glossary} />
        </div>
      )}
      {overflow && !message.pending && !message.error ? (
        <button
          type="button"
          className="msg-toggle"
          onClick={() => setCollapsed((value) => !value)}
        >
          {collapsed ? "显示全部" : "收起"}
        </button>
      ) : null}
      {showActions ? (
        <div className="action-row action-row-primary" aria-label="讲给我听或做一题">
          <button type="button" className="action-btn action-retell" onClick={() => onRetell(message)}>
            🧠 讲给我听
          </button>
          <button type="button" className="action-btn action-practice" onClick={() => onPractice(message)}>
            📝 做一题
          </button>
        </div>
      ) : null}
      {showActions ? (
        <div className="action-row" aria-label="下一手动作">
          {actions.map((action) => (
            <button
              key={action.key}
              type="button"
              className={`action-btn${action.feedback === "just_right" ? " action-ok" : ""}${
                action.feedback && message.feedback === action.feedback ? " active" : ""
              }`}
              disabled={message.feedbackBusy || Boolean(message.feedback)}
              onClick={() => handleAction(action)}
            >
              {action.feedback && message.feedback === action.feedback ? `已记下 · ${action.label}` : action.label}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
