import { normalizeFocusText, type SourceKindId } from "./focusPick";
import type { FocusSourceKind } from "./multiFocus";

interface ExcerptActions {
  appendExcerpt: (text: string, source: FocusSourceKind) => void;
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
    // earlier excerpts or the screenshot text.
    excerpts.appendExcerpt(text, "excerpt");
    setSourceId(source);
  };

  const openCapture = () => setCaptureOpen(true);
  const closeCapture = () => setCaptureOpen(false);

  const confirmCapture = (text: string) => {
    // Screenshot recognized text joins the focus list as its own item; the
    // manual focus line and earlier excerpts are kept alongside it.
    excerpts.appendExcerpt(text, "capture");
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
