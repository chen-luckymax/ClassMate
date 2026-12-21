import type { FormEvent, RefObject } from "react";
import type { Note, SignalName } from "../../../shared/api/client";
import { QUICK_ASKS, type ChatMessage, type LevelAction } from "../services/chat";
import type { SourceKindId } from "../services/focusPick";
import type { Excerpt } from "../services/multiFocus";
import { sectionContextLabel } from "../services/sectionContext";
import type { ClassroomSection, GlossaryTerm } from "../services/noteModel";
import { ChatMessageItem } from "./ChatMessageItem";
import { CompanionFocus } from "./CompanionFocus";
import { CompanionHead } from "./CompanionHead";
import { CompanionInput } from "./CompanionInput";

interface ClassroomChatProps {
  note: Note | null; sections: ClassroomSection[]; activeSection: ClassroomSection | null;
  runId: string | null; messages: ChatMessage[]; input: string; asking: boolean;
  focusText: string; sourceId: SourceKindId; captureOpen: boolean;
  chatEndRef: RefObject<HTMLDivElement | null>; inputRef: RefObject<HTMLInputElement | null>;
  glossary: GlossaryTerm[]; excerpts: Excerpt[]; pendingTerm: string;
  onInputChange: (value: string) => void;
  onAskFollowUp: (question: string, bubbleLabel?: string) => void;
  onAskHereUnsure: () => void; onSubmit: (event: FormEvent) => void; onStop: () => void;
  onFeedback: (message: ChatMessage, signal: SignalName) => void;
  onLevelAction: (message: ChatMessage, action: LevelAction) => void;
  onRetell: (message: ChatMessage) => void; onPractice: (message: ChatMessage) => void;
  retellLabel: string; onEndRetell: () => void; retellActive: boolean;
  onClearFocus: () => void; onRemoveExcerpt: (id: string) => void; onClearExcerpts: () => void;
  onPickScreen: () => void; onPickText: (text: string) => void; onSaveFocus: (text: string) => void;
  onCloseCapture: () => void; onSendCapture: (image: string, question: string) => void;
}

export function ClassroomChat(props: ClassroomChatProps) {
  const {
    note, sections, activeSection, runId, messages, input, asking, focusText, sourceId, captureOpen,
    chatEndRef, inputRef, glossary, excerpts, pendingTerm,
    onInputChange, onAskFollowUp, onAskHereUnsure, onSubmit, onStop, onFeedback, onLevelAction,
    onRetell, onPractice, retellLabel, onEndRetell, retellActive,
    onClearFocus, onRemoveExcerpt, onClearExcerpts, onPickScreen, onPickText, onSaveFocus,
    onCloseCapture, onSendCapture,
  } = props;
  const lastPetId = [...messages].reverse().find((message) => message.role === "pet")?.id ?? null;
  const contextLabel = sectionContextLabel(sections, activeSection);

  return (
    <aside className="companion" aria-label="小页陪学">
      <CompanionHead sectionTitle={activeSection?.title || null} />

      <div className="companion-body">
        <div className="context-row">
          <span>{contextLabel}{pendingTerm ? ` · 术语「${pendingTerm}」` : ""}</span>
        </div>
        <CompanionFocus
          focusText={focusText} sourceId={sourceId} disabled={!note || asking} captureDisabled={!note}
          captureOpen={captureOpen} inputRef={inputRef} excerpts={excerpts}
          onClearFocus={onClearFocus} onRemoveExcerpt={onRemoveExcerpt} onClearExcerpts={onClearExcerpts}
          onPickScreen={onPickScreen} onPickText={onPickText} onSaveFocus={onSaveFocus}
          onCloseCapture={onCloseCapture} onSendCapture={onSendCapture}
        />
        <div className="quick-actions">
          {QUICK_ASKS.map((item) => (
            <button
              key={item.label}
              type="button"
              className="quick-btn"
              disabled={!note || asking || retellActive}
              onClick={() => (item.label === "这里不懂" ? onAskHereUnsure() : onAskFollowUp(item.question, item.label))}
            >
              {item.label}
            </button>
          ))}
        </div>
        <div className="chat-log">
          {messages.map((message) => (
            <ChatMessageItem
              key={message.id}
              message={message}
              isLatestPet={message.id === lastPetId}
              runId={runId}
              glossary={glossary}
              onFeedback={onFeedback}
              onLevelAction={onLevelAction}
              onRetell={onRetell}
              onPractice={onPractice}
            />
          ))}
          <div ref={chatEndRef} />
        </div>
      </div>

      {retellLabel ? (
        <div className="retell-bar" role="status">
          <span>{retellLabel}</span>
          <button type="button" className="retell-end" disabled={asking} onClick={onEndRetell}>
            结束复述
          </button>
        </div>
      ) : null}
      <CompanionInput
        input={input}
        noteLoaded={!!note}
        asking={asking}
        inputRef={inputRef}
        onInputChange={onInputChange}
        onSubmit={onSubmit}
        onStop={onStop}
      />
    </aside>
  );
}
