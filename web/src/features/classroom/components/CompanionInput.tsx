import type { FormEvent, RefObject } from "react";
import { Send, Sparkles, Square } from "lucide-react";

interface CompanionInputProps {
  input: string;
  noteLoaded: boolean;
  asking: boolean;
  inputRef: RefObject<HTMLInputElement | null>;
  onInputChange: (value: string) => void;
  onSubmit: (event: FormEvent) => void;
  onStop: () => void;
}

/** Companion question box: input, send, stop and the input hint. */
export function CompanionInput({ input, noteLoaded, asking, inputRef, onInputChange, onSubmit, onStop }: CompanionInputProps) {
  return (
    <div className="companion-input">
      <form className="input-row" onSubmit={onSubmit}>
        <input
          ref={inputRef}
          value={input}
          onChange={(event) => onInputChange(event.target.value)}
          placeholder={noteLoaded ? "问问小页这一段…" : "笔记还在加载"}
          aria-label="向小页提问"
          maxLength={2000}
          disabled={!noteLoaded || asking}
        />
        <button className="send-btn" type="submit" aria-label="发送" disabled={!noteLoaded || asking || !input.trim()}>
          {asking ? <Sparkles size={14} aria-hidden="true" /> : <Send size={14} aria-hidden="true" />}
        </button>
        {asking ? (
          <button className="stop-btn" type="button" onClick={onStop} aria-label="停止生成">
            <Square size={11} aria-hidden="true" />
            停止
          </button>
        ) : null}
      </form>
      <div className="companion-hint">
        <span>只讲当前这一节，不装懂</span>
        <span>Enter 发送</span>
      </div>
    </div>
  );
}
