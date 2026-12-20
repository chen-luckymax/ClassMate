import type {
  Anchor,
  Explanation,
  ExplanationStreamStart,
  ExplanationStreamStatus,
  SignalName,
} from "../../../shared/api/client";

export const DEFAULT_ASK = "这一段我没太听懂，用大白话讲讲在说什么、为什么。";

export const QUICK_ASKS: Array<{ label: string; question: string }> = [
  { label: "这里不懂", question: DEFAULT_ASK },
  { label: "举个例子", question: "请结合当前课程内容，给一个最小、能照着做的例子帮我理解这一段。" },
  { label: "考考我", question: "请根据当前内容出一道检查题，先不要给答案。" },
  { label: "为什么", question: "这里为什么要这样做？如果不这样做会怎样？" },
];

export const FEEDBACK: Array<{ label: string; signal: SignalName; className: string }> = [
  { label: "讲得太快", signal: "too_fast", className: "feedback-slow" },
  { label: "刚好", signal: "just_right", className: "feedback-ok" },
  { label: "没听懂", signal: "not_understood", className: "feedback-bad" },
];

/** Section binding carried with one question so a follow-up never loses its anchor. */
export interface FocusContext {
  sectionId: string;
  sectionTitle: string;
  sectionStart: number | null;
  sectionEnd: number | null;
}

export interface ChatMessage {
  id: number; role: "user" | "pet"; text: string;
  meta?: string; anchors?: Anchor[]; grounded?: boolean; mode?: string;
  degraded?: boolean; explanationId?: string; pending?: boolean; error?: boolean;
  concept?: string; level?: string; strategy?: string; sourceKind?: string;
  greeting?: boolean; feedback?: SignalName; feedbackBusy?: boolean;
  /** Exact cropped screenshot the learner chose to send (data URL). */
  image?: string;
  /** Anchor context kept on the original question so a follow-up keeps it. */
  focusText?: string; focusContext?: FocusContext | null; playhead?: number | null;
  excerpts?: string[]; term?: string;
  /** Short label shown in the user bubble; the full question still goes out. */
  bubbleLabel?: string;
}

export function greetingMessage(id: number): ChatMessage {
  return {
    id,
    role: "pet",
    text: "我在这儿。笔记已经打开了，想先弄懂哪一段？",
    grounded: true,
    mode: "scaffold",
    greeting: true,
  };
}

// -- 讲解分级 / 策略（与桌宠 tutor.focus_flow 的选项语义保持一致） ----------

export const LEVELS = ["L1", "L2", "L3", "L4"] as const;

export type LevelKey = (typeof LEVELS)[number];

export const LEVEL_LABELS: Record<LevelKey, string> = {
  L1: "一句话",
  L2: "通俗讲",
  L3: "配例子",
  L4: "完整讲",
};

export type StrategyKey = "what" | "why" | "plain" | "example";

export const STRATEGY_OPTIONS: Array<{ key: StrategyKey; label: string; question: string }> = [
  { key: "what", label: "这段在干嘛", question: "这一段在干嘛？它具体做了什么、表达了什么？" },
  { key: "why", label: "为什么这样", question: "这里为什么要这样做？如果不这样做会怎样？" },
  { key: "plain", label: "换个说法", question: "请换一个更通俗的说法，把这一小段再讲一遍。" },
  { key: "example", label: "举个例子", question: "请给一个最小的例子，能照着做、照着敲。" },
];

export type LevelActionKey =
  | "one"
  | "detail"
  | "plain"
  | "example"
  | "upgrade"
  | "enough"
  | "miss";

export interface LevelAction {
  key: LevelActionKey;
  label: string;
  nextLevel: "" | LevelKey;
  strategy: "" | StrategyKey;
  question: string;
  /** enough/miss route through onFeedback instead of onLevelAction. */
  feedback?: SignalName;
}

const ENOUGH_ACTION: LevelAction = {
  key: "enough",
  label: "懂了",
  nextLevel: "",
  strategy: "",
  question: "",
  feedback: "just_right",
};

const MISS_ACTION: LevelAction = {
  key: "miss",
  label: "还没懂",
  nextLevel: "",
  strategy: "",
  question: "",
  feedback: "not_understood",
};

/** Per-level follow-up actions; mirrors ``focus_flow.level_actions`` + ``_AFTER_MISS``. */
export const LEVEL_ACTIONS: Record<LevelKey, LevelAction[]> = {
  L1: [
    {
      key: "detail",
      label: "再说详细点",
      nextLevel: "L2",
      strategy: "",
      question: "还是有点简略，请把这一小段展开讲清楚一点。",
    },
    {
      key: "plain",
      label: "换个说法",
      nextLevel: "L2",
      strategy: "plain",
      question: "请换一个更通俗的说法，把这一小段再讲一遍。",
    },
    {
      key: "example",
      label: "举个例子",
      nextLevel: "L3",
      strategy: "example",
      question: "请给一个最小、能照着做/照着敲的例子。",
    },
    ENOUGH_ACTION,
    MISS_ACTION,
  ],
  L2: [
    {
      key: "example",
      label: "给例子",
      nextLevel: "L3",
      strategy: "example",
      question: "请给一个最小、能照着做/照着敲的例子。",
    },
    {
      key: "upgrade",
      label: "完整讲一遍",
      nextLevel: "L4",
      strategy: "",
      question: "请把这一小段完整讲一遍：分步推导 + 例子 + 常见误区。",
    },
    ENOUGH_ACTION,
    MISS_ACTION,
  ],
  L3: [
    {
      key: "upgrade",
      label: "完整讲一遍",
      nextLevel: "L4",
      strategy: "",
      question: "请把这一小段完整讲一遍：分步推导 + 例子 + 常见误区。",
    },
    ENOUGH_ACTION,
    MISS_ACTION,
  ],
  L4: [ENOUGH_ACTION, MISS_ACTION],
};

/** Follow-up actions shown when the answer level was left to auto. */
export const DEFAULT_FOLLOW_ACTIONS: LevelAction[] = [
  {
    key: "one",
    label: "一句话说",
    nextLevel: "L1",
    strategy: "",
    question: "请用一句话直答：先点出结论，说明这一小段在干什么。",
  },
  {
    key: "example",
    label: "给例子",
    nextLevel: "L3",
    strategy: "example",
    question: "请给一个最小、能照着做/照着敲的例子。",
  },
  {
    key: "upgrade",
    label: "完整讲一遍",
    nextLevel: "L4",
    strategy: "",
    question: "请把这一小段完整讲一遍：分步推导 + 例子 + 常见误区。",
  },
  ENOUGH_ACTION,
  MISS_ACTION,
];

export interface PendingExchangeInput {
  userId: number; petId: number; question: string; userMeta: string; concept: string;
  focusText: string; focusContext: FocusContext | null; playhead: number | null;
  excerpts: string[]; term: string; bubbleLabel?: string; image?: string;
}

export function appendPendingExchange(prev: ChatMessage[], input: PendingExchangeInput): ChatMessage[] {
  const { userId, petId, question, userMeta, concept, focusText, focusContext, playhead, excerpts, term, bubbleLabel, image } = input;
  return [
    ...prev,
    { id: userId, role: "user", text: question, meta: userMeta, focusText, focusContext, playhead, excerpts, term, bubbleLabel, image },
    {
      id: petId, role: "pet", text: "", meta: image ? "小页 · 正在看截图" : "小页 · 正在想…", pending: true, anchors: [],
      concept, focusText, focusContext, playhead, excerpts, term,
    },
  ];
}

function patchMessage(messages: ChatMessage[], id: number, patch: Partial<ChatMessage>): ChatMessage[] {
  return messages.map((message) => (message.id === id ? { ...message, ...patch } : message));
}

export function applyStatus(
  messages: ChatMessage[],
  petId: number,
  status: ExplanationStreamStatus,
): ChatMessage[] {
  const meta = status.model ? "小页 · 正在想…" : "小页 · 正在整理这一节";
  return messages.map((message) =>
    message.id === petId && message.pending ? { ...message, meta } : message,
  );
}

export function applyStart(
  messages: ChatMessage[],
  petId: number,
  start: ExplanationStreamStart,
): ChatMessage[] {
  const meta = start.degraded
    ? "小页 · 模型不可用，已用支架讲解"
    : start.mode === "model"
      ? "小页 · 正在讲"
      : start.mode === "vision"
        ? "小页 · 看图回答"
        : start.mode === "chat"
          ? "小页 · 正在回你"
          : "小页 · 支架讲解";
  return patchMessage(messages, petId, {
    meta,
    degraded: start.degraded,
    mode: start.mode,
    explanationId: start.id,
    level: start.level ?? "",
    sourceKind: start.source_kind ?? "",
  });
}

export function applyAnchor(messages: ChatMessage[], petId: number, anchor: Anchor): ChatMessage[] {
  return messages.map((message) => {
    if (message.id !== petId) return message;
    const existing = message.anchors ?? [];
    if (existing.some((item) => item.timecode === anchor.timecode && item.text === anchor.text)) {
      return message;
    }
    return { ...message, anchors: [...existing, anchor] };
  });
}

export function applyDelta(messages: ChatMessage[], petId: number, text: string): ChatMessage[] {
  return messages.map((message) =>
    message.id === petId ? { ...message, text: message.text + text } : message,
  );
}

export function applyResult(messages: ChatMessage[], petId: number, result: Explanation): ChatMessage[] {
  const meta = result.degraded
    ? "小页 · 模型不可用，已用支架讲解"
    : result.mode === "model"
      ? "小页 · 结合这一节讲解"
      : result.mode === "vision"
        ? "小页 · 看图回答"
        : result.mode === "chat"
          ? "小页 · 随便聊聊"
          : result.grounded
            ? "小页 · 支架讲解"
            : "小页 · 没找到直接证据";
  return patchMessage(messages, petId, {
    text: result.answer,
    anchors: result.anchors,
    grounded: result.grounded,
    mode: result.mode,
    degraded: result.degraded,
    explanationId: result.id,
    pending: false,
    meta,
    level: result.level ?? "",
    strategy: result.strategy ?? "",
    sourceKind: result.source_kind ?? "",
  });
}

export function applyFailure(messages: ChatMessage[], petId: number, text: string): ChatMessage[] {
  return messages.map((message) =>
    message.id === petId
      ? {
          ...message,
          text: message.text ? `${message.text}\n\n（生成中断：${text}）` : text,
          pending: false,
          error: true,
          meta: "小页 · 这次没答上来",
        }
      : message,
  );
}

export function applyStopped(messages: ChatMessage[], petId: number): ChatMessage[] {
  return messages.map((message) =>
    message.id === petId
      ? {
          ...message,
          text: message.text || "已停止生成。",
          pending: false,
          error: false,
          meta: "小页 · 已停止生成",
        }
      : message,
  );
}

export function feedbackLabel(signal: SignalName): string {
  return FEEDBACK.find((item) => item.signal === signal)?.label ?? "已记录";
}