import { normalizeFocusText, type SourceKindId } from "./focusPick";

interface ExcerptActions {
  appendExcerpt: (text: string) => void;
  removeExcerpt: (id: string) => void;
  clearExcerpts: () => void;
}

/** Bound focus/capture actions wired to the chat hook's state setters. */
export function makeFocusActions(
  setFocusText: (value: string) => void,
  setSourceId: (value: SourceKindId) => void,
  setCaptureOpen: (value: boolean) => void,
  excerpts: ExcerptActions,
) {
  const pickFocus = (raw: string, source: SourceKindId = "note") => {
    const text = normalizeFocusText(raw);
    if (!text) return;
    // A circled snippet joins the multi-select list; it never silently drops
    // earlier excerpts.
    excerpts.appendExcerpt(text);
    setSourceId(source);
  };

  const openCapture = () => setCaptureOpen(true);
  const closeCapture = () => setCaptureOpen(false);

  const confirmCapture = (text: string) => {
    setFocusText(text);
    setSourceId("screen");
    setCaptureOpen(false);
  };

  const saveFocusEdit = (text: string) => {
    const cleaned = normalizeFocusText(text);
    if (cleaned) setFocusText(cleaned);
  };

  return {
    pickFocus,
    openCapture,
    closeCapture,
    confirmCapture,
    saveFocusEdit,
    ...excerpts,
  };
}
