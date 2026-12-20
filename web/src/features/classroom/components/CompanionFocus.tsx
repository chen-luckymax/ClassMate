import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { FOCUS_TEXT_MIN, normalizeFocusText, type SourceKindId } from "../services/focusPick";
import type { Excerpt } from "../services/multiFocus";
import { FocusCapturePanel } from "./FocusCapturePanel";
import { FocusPickRow } from "./FocusPickRow";

/** Cap a dragged text excerpt to the focus bound. */
const TEXT_PICK_LIMIT = 300;

interface CompanionFocusProps {
  focusText: string;
  sourceId: SourceKindId;
  disabled: boolean;
  captureDisabled: boolean;
  captureOpen: boolean;
  inputRef: RefObject<HTMLInputElement | null>;
  excerpts: Excerpt[];
  onClearFocus: () => void;
  onRemoveExcerpt: (id: string) => void;
  onClearExcerpts: () => void;
  onPickScreen: () => void;
  onPickText: (text: string) => void;
  onSaveFocus: (text: string) => void;
  onCloseCapture: () => void;
  onSendCapture: (image: string, question: string) => void;
}

/** Focus source row, multi-select pick mode and the screen-capture modal it opens. */
export function CompanionFocus({
  focusText,
  sourceId,
  disabled,
  captureDisabled,
  captureOpen,
  inputRef,
  excerpts,
  onClearFocus,
  onRemoveExcerpt,
  onClearExcerpts,
  onPickScreen,
  onPickText,
  onSaveFocus,
  onCloseCapture,
  onSendCapture,
}: CompanionFocusProps) {
  const [picking, setPicking] = useState(false);
  const cleanupRef = useRef<(() => void) | null>(null);

  const stopPicking = useCallback(() => {
    cleanupRef.current?.();
    cleanupRef.current = null;
    setPicking(false);
  }, []);

  const startPicking = useCallback(() => {
    if (disabled) return;
    const onMouseUp = () => {
      const selection = window.getSelection();
      const text = normalizeFocusText(selection?.toString() ?? "").slice(0, TEXT_PICK_LIMIT);
      // Keep picking mode alive: the next selection appends another excerpt.
      if (text.length >= FOCUS_TEXT_MIN) onPickText(text);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") stopPicking();
    };
    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("keydown", onKey);
    cleanupRef.current = () => {
      document.removeEventListener("mouseup", onMouseUp);
      document.removeEventListener("keydown", onKey);
    };
    setPicking(true);
  }, [disabled, onPickText, stopPicking]);

  useEffect(() => () => cleanupRef.current?.(), []);

  const handleSend = (image: string, question: string) => {
    onSendCapture(image, question);
    requestAnimationFrame(() => inputRef.current?.focus());
  };

  return (
    <>
      <FocusPickRow
        focusText={focusText}
        sourceId={sourceId}
        disabled={disabled}
        captureDisabled={captureDisabled}
        picking={picking}
        excerpts={excerpts}
        onClearFocus={onClearFocus}
        onRemoveExcerpt={onRemoveExcerpt}
        onClearExcerpts={onClearExcerpts}
        onPickScreen={onPickScreen}
        onPickText={startPicking}
        onSaveFocus={onSaveFocus}
      />
      {picking ? (
        <div className="pick-hint">
          <span>拖动选中文字，松开就加入摘录；按 Esc 取消（不清空已有摘录）。</span>
          <button type="button" className="quick-btn" onClick={stopPicking}>
            取消
          </button>
        </div>
      ) : null}
      <FocusCapturePanel
        open={captureOpen}
        disabled={disabled}
        onClose={onCloseCapture}
        onSend={handleSend}
      />
    </>
  );
}
