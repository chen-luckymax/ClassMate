import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import type { Note, NoteCue } from "../../../shared/api/client";
import { appendPendingExchange, applyStopped, greetingMessage, type ChatMessage, type LevelAction } from "../services/chat";
import { buildHistory } from "../services/chatHistory";
import { runExplanation } from "../services/explainRunner";
import { resolveAskContext, type AskContext } from "../services/askContext";
import { DEFAULT_SOURCE_ID, sourceKindFor, type SourceKindId } from "../services/focusPick";
import { makeFocusActions } from "../services/focusActions";
import { buildHereFocus } from "../services/hereFocus";
import { addExcerpt, clearExcerpts, removeExcerpt, type Excerpt } from "../services/multiFocus";
import type { ClassroomSection } from "../services/noteModel";

interface ChatOptions {
  runId: string | null; note: Note | null; concept: string;
  playhead: number | null; activeSection: ClassroomSection | null; cues: NoteCue[];
}

interface AskOptions {
  level?: string; strategy?: string; focusText?: string; concept?: string;
  playhead?: number | null; term?: string; anchor?: ChatMessage | null; bubbleLabel?: string;
  /** Cropped screenshot chosen by the learner; sent straight to the vision model. */
  image?: string;
}

export function useClassroomChat({ runId, note, concept, playhead, activeSection, cues }: ChatOptions) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [asking, setAsking] = useState(false);
  const [level, setLevel] = useState("");
  const [strategy, setStrategy] = useState("");
  const [focusText, setFocusText] = useState("");
  const [sourceId, setSourceId] = useState<SourceKindId>(DEFAULT_SOURCE_ID);
  const [captureOpen, setCaptureOpen] = useState(false);
  const [excerpts, setExcerpts] = useState<Excerpt[]>([]);
  const [pendingTerm, setPendingTerm] = useState("");
  const askAbort = useRef<AbortController | null>(null);
  const activePetId = useRef<number | null>(null);
  const messageId = useRef(0);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const messagesRef = useRef<ChatMessage[]>([]);
  useEffect(() => { messagesRef.current = messages; }, [messages]);
  useEffect(() => {
    askAbort.current?.abort();
    activePetId.current = null;
    messageId.current = note ? 1 : 0;
    setMessages(note ? [greetingMessage(1)] : []);
    setAsking(false); setInput(""); setLevel(""); setStrategy("");
    setFocusText(""); setSourceId(DEFAULT_SOURCE_ID);
    setCaptureOpen(false); setExcerpts([]); setPendingTerm("");
    return () => askAbort.current?.abort();
  }, [runId, note]);
  useEffect(() => { chatEndRef.current?.scrollIntoView({ block: "end" }); }, [messages]);

  const ask = useCallback(
    async (rawQuestion: string, options: AskOptions = {}) => {
      const question = rawQuestion.trim() || (options.image ? "看看这块，帮我讲讲这是什么、有没有问题。" : "");
      if (!question || !runId || asking) return;
      setInput(""); setAsking(true);
      messageId.current += 2;
      const petId = messageId.current;
      const ctx: AskContext = options.image
        ? { focusText: "", focusContext: null, playhead: options.playhead ?? playhead, concept: "", term: "", excerpts: [] }
        : resolveAskContext(options.anchor ?? null, {
            focusText, excerpts, concept, playhead, activeSection, term: options.term,
          });
      setMessages((prev) => appendPendingExchange(prev, {
        userId: petId - 1, petId, question, userMeta: "你",
        concept: ctx.concept, focusText: ctx.focusText, focusContext: ctx.focusContext,
        playhead: ctx.playhead, excerpts: ctx.excerpts, term: ctx.term,
        bubbleLabel: options.image ? undefined : options.bubbleLabel, image: options.image,
      }));
      const history = buildHistory(messagesRef.current);
      const controller = new AbortController();
      askAbort.current = controller; activePetId.current = petId;
      try {
        await runExplanation({
          question, runId, playhead: ctx.playhead, concept: ctx.concept, focusText: ctx.focusText,
          level: options.level ?? level, strategy: options.strategy ?? strategy,
          sourceKind: options.image ? "" : sourceKindFor(sourceId), focusContext: ctx.focusContext,
          image: options.image, history,
        }, setMessages, petId, controller);
      } finally {
        setAsking(false);
        if (activePetId.current === petId) activePetId.current = null;
        if (askAbort.current === controller) askAbort.current = null;
      }
    },
    [asking, concept, excerpts, focusText, level, playhead, runId, sourceId, strategy, activeSection],
  );
  const anchorOf = () =>
    [...messagesRef.current].reverse().find((item) => item.role === "user" && !item.greeting) ?? null;
  /** Quick follow-up (举个例子/考考我/为什么…) reuses the original anchor. */
  const askFollowUp = useCallback(
    (question: string, bubbleLabel?: string) => { void ask(question, { anchor: anchorOf(), bubbleLabel }); },
    [ask],
  );
  const askLevelAction = useCallback(
    (action: LevelAction) => {
      if (action.key === "enough" || action.key === "miss") return;
      if (action.nextLevel) setLevel(action.nextLevel);
      setStrategy(action.strategy || "");
      void ask(action.question, {
        level: action.nextLevel || undefined, strategy: action.strategy || undefined, anchor: anchorOf(),
        bubbleLabel: action.label,
      });
    },
    [ask],
  );
  const askHereUnsure = useCallback(() => {
    const { focus, concept: fallbackConcept } = buildHereFocus(activeSection, cues, playhead, concept);
    if (!focus) return;
    void ask("这一段我没太听懂，用大白话讲讲在说什么、为什么。", {
      focusText: focus, concept: fallbackConcept, bubbleLabel: "这里不懂",
    });
  }, [activeSection, cues, playhead, concept, ask]);
  const askTerm = useCallback((term: string) => {
    setPendingTerm(term);
    setInput(`解释一下「${term}」`);
  }, []);
  const focus = makeFocusActions(setFocusText, setSourceId, setCaptureOpen, {
    appendExcerpt: (text: string, source) => setExcerpts((prev) => addExcerpt(prev, text, source)),
    removeExcerpt: (id: string) => setExcerpts((prev) => removeExcerpt(prev, id)),
    clearExcerpts: () => setExcerpts(clearExcerpts()),
  });
  const stop = useCallback(() => {
    const controller = askAbort.current;
    if (!controller) return;
    controller.abort();
    const petId = activePetId.current;
    if (petId != null) setMessages((prev) => applyStopped(prev, petId));
    setAsking(false);
  }, []);
  const submit = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      void ask(input, { term: pendingTerm, bubbleLabel: pendingTerm ? `术语「${pendingTerm}」` : undefined });
      setPendingTerm("");
    },
    [ask, input, pendingTerm],
  );
  const sendCapture = useCallback(
    (image: string, question: string) => {
      setCaptureOpen(false);
      void ask(question, { image });
    },
    [ask],
  );
  return {
    messages, setMessages, input, setInput, asking, chatEndRef,
    ask, askFollowUp, askLevelAction, askHereUnsure, askTerm, stop, submit,
    level, setLevel, strategy, setStrategy,
    focusText, setFocusText, sourceId, setSourceId, pickFocus: focus.pickFocus,
    excerpts, appendExcerpt: focus.appendExcerpt, removeExcerpt: focus.removeExcerpt,
    clearExcerpts: focus.clearExcerpts,
    captureOpen, openCapture: focus.openCapture, closeCapture: focus.closeCapture,
    sendCapture, saveFocusEdit: focus.saveFocusEdit, pendingTerm,
  };
}