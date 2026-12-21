import {
  useCallback, useEffect, useState, type Dispatch, type FormEvent, type MutableRefObject, type SetStateAction,
} from "react";
import { answerRetell, endRetell, fetchActiveRetell, startRetell, type RetellSession } from "../../../shared/api/client";
import type { ChatMessage } from "../services/chat";
import { applyRetellFailure, applyRetellResult, retellPendingPet } from "../services/retell";

interface RetellHookOptions {
  runId: string | null;
  noteKey: unknown;
  concept: string;
  input: string;
  setInput: (value: string) => void;
  asking: boolean;
  setAsking: (value: boolean) => void;
  messageIdRef: MutableRefObject<number>;
  messagesRef: MutableRefObject<ChatMessage[]>;
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
}

export function useClassroomRetell(options: RetellHookOptions) {
  const { runId, noteKey, concept, input, setInput, asking, setAsking, messageIdRef, messagesRef, setMessages } = options;
  const [session, setSession] = useState<RetellSession | null>(null);

  useEffect(() => {
    setSession(null);
    if (!runId || !noteKey) return;
    const controller = new AbortController();
    fetchActiveRetell(runId, controller.signal)
      .then((active) => {
        if (!controller.signal.aborted && active?.can_continue) setSession(active);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [runId, noteKey]);

  const allocPetId = useCallback(() => {
    const maxExisting = messagesRef.current.reduce((highest, item) => Math.max(highest, item.id), 0);
    messageIdRef.current = Math.max(messageIdRef.current, maxExisting) + 2;
    return messageIdRef.current;
  }, [messageIdRef, messagesRef]);

  const start = useCallback(
    async (message: ChatMessage) => {
      if (!runId || asking) return;
      setAsking(true);
      const petId = allocPetId();
      setMessages((prev) => [...prev, retellPendingPet(petId, "小页 · 准备费曼复述…")]);
      try {
        const out = await startRetell({
          run_id: runId,
          concept: message.concept || concept,
          explanation_id: message.explanationId || "",
          source_text: (message.text || "").slice(0, 4000),
          use_model: true,
        });
        setSession(out);
        setMessages((prev) => applyRetellResult(prev, petId, out));
      } catch (err) {
        const text = err instanceof Error ? err.message : "复述没开始成，请再点一次";
        setMessages((prev) => applyRetellFailure(prev, petId, text));
      } finally {
        setAsking(false);
      }
    },
    [allocPetId, asking, concept, runId, setAsking, setMessages],
  );

  const answer = useCallback(
    async (raw: string) => {
      const text = raw.trim();
      if (!text || !session?.can_continue || asking || !runId) return;
      setInput("");
      setAsking(true);
      const petId = allocPetId();
      const userId = petId - 1;
      setMessages((prev) => [
        ...prev,
        { id: userId, role: "user", text, meta: "你 · 复述", concept: session.concept },
        retellPendingPet(petId, "小页 · 正在听你的复述…"),
      ]);
      try {
        const out = await answerRetell(session.id, text);
        setSession(out);
        setMessages((prev) => applyRetellResult(prev, petId, out));
      } catch (err) {
        const fail = err instanceof Error ? err.message : "复述没接上，请再说一次";
        setMessages((prev) => applyRetellFailure(prev, petId, fail));
      } finally {
        setAsking(false);
      }
    },
    [allocPetId, asking, runId, session, setAsking, setInput, setMessages],
  );

  const submit = useCallback(
    (event: FormEvent) => {
      event.preventDefault();
      void answer(input);
    },
    [answer, input],
  );

  const end = useCallback(async () => {
    if (!session?.can_continue || asking) return;
    setAsking(true);
    const petId = allocPetId();
    try {
      const out = await endRetell(session.id);
      setSession(null);
      setMessages((prev) => [
        ...prev,
        {
          id: petId, role: "pet", text: out.feedback || "好呀，这次先讲到这～", meta: "费曼复述 · 已结束",
          grounded: false, mode: "retell", concept: out.concept,
        },
      ]);
    } catch {
      setSession(null);
    } finally {
      setAsking(false);
    }
  }, [allocPetId, asking, session, setAsking, setMessages]);

  return { session, isActive: Boolean(session?.can_continue), start, submit, end };
}