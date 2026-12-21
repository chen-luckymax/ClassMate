import { useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import type { SignalName } from "../../../shared/api/client";
import { useClassroomChat } from "../hooks/useClassroomChat";
import { useClassroomFeedback } from "../hooks/useClassroomFeedback";
import { useClassroomRetell } from "../hooks/useClassroomRetell";
import { useClassroomSession } from "../hooks/useClassroomSession";
import type { ChatMessage } from "../services/chat";
import type { ClassroomSection } from "../services/noteModel";
import { retellBannerLabel } from "../services/retell";
import { ClassroomChat } from "./ClassroomChat";
import { ClassroomPaper } from "./ClassroomPaper";
import { ClassroomRail } from "./ClassroomRail";
import { TermHelpPopover } from "./TermHelpPopover";

interface ClassroomViewProps {
  runId: string | null; title?: string; course?: string; initialPlayhead?: number | null;
  onBack: () => void; onToast: (message: string) => void;
}

export function ClassroomView({ runId, initialPlayhead, onBack, onToast }: ClassroomViewProps) {
  const session = useClassroomSession({ runId, initialPlayhead });
  const cues = session.note?.cues ?? [];
  const chat = useClassroomChat({
    runId, note: session.note, concept: session.concept, playhead: session.playhead,
    activeSection: session.activeSection, cues,
  });
  const sendFeedback = useClassroomFeedback({
    runId, note: session.note, concept: session.concept, activeSection: session.activeSection,
    onToast, setLearner: session.setLearner, setMessages: chat.setMessages,
  });
  const retell = useClassroomRetell({
    runId, noteKey: session.note, concept: session.concept, input: chat.input, setInput: chat.setInput,
    asking: chat.asking, setAsking: chat.setAsking, messageIdRef: chat.messageIdRef,
    messagesRef: chat.messagesRef, setMessages: chat.setMessages,
  });
  const practiceFromAnswer = (message: ChatMessage) => void chat.ask(
    "请根据刚才这段讲解出一道检查题，先不要给答案，一次只出一道。",
    { anchor: message, bubbleLabel: "做一题", level: "L3" },
  );

  const inputRef = useRef<HTMLInputElement | null>(null);
  const [help, setHelp] = useState<{ term: string; anchor: HTMLElement } | null>(null);

  const selectSection = (section: ClassroomSection) => {
    session.setActiveSectionId(section.id);
    if (section.timed) session.setPlayhead(section.start);
    onToast(`已定位到 ${section.title || "当前段落"}`);
  };

  const handleAskTerm = (term: string) => {
    chat.askTerm(term);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  const handleHelpTerm = (term: string, anchor?: HTMLElement) => {
    setHelp((prev) => (prev && prev.term === term
      ? null
      : { term, anchor: anchor ?? prev?.anchor ?? document.body }));
  };

  const helpExplanation =
    session.classroomNote.glossary.find((item) => item.term === help?.term)?.explanation ?? "";

  if (!runId) {
    return (
      <main className="shell classroom-empty">
        <section className="empty-card">
          <span className="stamp">沉浸课堂</span>
          <h2>先在今日学习台选一节课。</h2>
          <p>课堂页会打开已经整理好的笔记，小页会带着当前小节陪你问问题。</p>
          <button className="btn btn-primary" type="button" onClick={onBack}>
            <ArrowLeft size={15} aria-hidden="true" />
            回今日学习台
          </button>
        </section>
      </main>
    );
  }

  return (
    <main className="classroom-shell" aria-label="沉浸课堂">
      <ClassroomRail
        classroomNote={session.classroomNote}
        sections={session.sections}
        activeSectionId={session.activeSectionId}
        conceptEntries={session.conceptEntries}
        onBack={onBack}
        onSelectSection={selectSection}
        onAskTerm={handleAskTerm}
        onHelpTerm={handleHelpTerm}
      />
      <ClassroomPaper
        runId={runId}
        classroomNote={session.classroomNote}
        activeSection={session.activeSection}
        loading={session.loading}
        loadError={session.loadError}
        onRetry={session.reload}
        onPickFocus={chat.pickFocus}
        onHelpTerm={handleHelpTerm}
      />
      <ClassroomChat
        note={session.note}
        sections={session.sections}
        activeSection={session.activeSection}
        runId={runId}
        messages={chat.messages}
        input={chat.input}
        asking={chat.asking}
        focusText={chat.focusText}
        sourceId={chat.sourceId}
        captureOpen={chat.captureOpen}
        chatEndRef={chat.chatEndRef}
        inputRef={inputRef}
        glossary={session.classroomNote.glossary}
        excerpts={chat.excerpts}
        pendingTerm={chat.pendingTerm}
        onInputChange={chat.setInput}
        onAskFollowUp={(question, bubbleLabel) => void chat.askFollowUp(question, bubbleLabel)}
        onAskHereUnsure={chat.askHereUnsure}
        onSubmit={retell.isActive ? retell.submit : chat.submit}
        onStop={chat.stop}
        onFeedback={(message: ChatMessage, signal: SignalName) => void sendFeedback(message, signal)}
        onLevelAction={(_message, action) => void chat.askLevelAction(action)}
        onRetell={(message) => void retell.start(message)}
        onPractice={practiceFromAnswer}
        retellLabel={retellBannerLabel(retell.session)}
        retellActive={retell.isActive}
        onEndRetell={() => void retell.end()}
        onClearFocus={() => chat.setFocusText("")}
        onRemoveExcerpt={chat.removeExcerpt}
        onClearExcerpts={chat.clearExcerpts}
        onPickScreen={chat.openCapture}
        onPickText={(text) => chat.pickFocus(text, "note")}
        onSaveFocus={chat.saveFocusEdit}
        onCloseCapture={chat.closeCapture}
        onSendCapture={chat.sendCapture}
      />
      {help ? (
        <TermHelpPopover
          term={help.term}
          explanation={helpExplanation}
          anchor={help.anchor}
          onClose={() => setHelp(null)}
        />
      ) : null}
    </main>
  );
}
