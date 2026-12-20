import { useCallback, type Dispatch, type SetStateAction } from "react";
import {
  fetchLearnerMe,
  postSignal,
  type LearnerMe,
  type Note,
  type NoteSection,
  type SignalName,
} from "../../../shared/api/client";
import { feedbackLabel, type ChatMessage } from "../services/chat";

interface ClassroomFeedbackOptions {
  runId: string | null;
  note: Note | null;
  concept: string;
  activeSection: NoteSection | null;
  onToast: (message: string) => void;
  setLearner: (learner: LearnerMe) => void;
  setMessages: Dispatch<SetStateAction<ChatMessage[]>>;
}

export function useClassroomFeedback({
  runId,
  note,
  concept,
  activeSection,
  onToast,
  setLearner,
  setMessages,
}: ClassroomFeedbackOptions) {
  return useCallback(
    async (target: ChatMessage, signal: SignalName) => {
      if (!runId || !note || target.feedbackBusy || target.feedback) return;
      const chosenConcept = (target.concept || concept || activeSection?.title || "").trim().slice(0, 80);
      if (!chosenConcept) {
        onToast("先在左侧选一个概念或章节，再记录理解反馈。");
        return;
      }
      setMessages((prev) =>
        prev.map((item) => (item.id === target.id ? { ...item, feedbackBusy: true } : item)),
      );
      try {
        const out = await postSignal({
          concept: chosenConcept,
          signal,
          source_ref: "web:classroom",
          media_id: runId,
          detail: target.explanationId ? { explanation_id: target.explanationId } : undefined,
        });
        setMessages((prev) =>
          prev.map((item) =>
            item.id === target.id ? { ...item, feedback: signal, feedbackBusy: false } : item,
          ),
        );
        onToast(`已记下「${out.concept}」：${feedbackLabel(signal)}，掌握度 ${Math.round(out.mastery * 100)}%。`);
        fetchLearnerMe()
          .then((payload) => setLearner(payload))
          .catch(() => undefined);
      } catch (err) {
        setMessages((prev) =>
          prev.map((item) => (item.id === target.id ? { ...item, feedbackBusy: false } : item)),
        );
        onToast(err instanceof Error ? err.message : "反馈没记上，请稍后再试。");
      }
    },
    [activeSection, concept, note, onToast, runId, setLearner, setMessages],
  );
}