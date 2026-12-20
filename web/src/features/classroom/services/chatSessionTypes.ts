import type { Note, NoteCue } from "../../../shared/api/client";
import type { ClassroomSection } from "../services/noteModel";

export interface ChatOptions {
  runId: string | null;
  note: Note | null;
  concept: string;
  playhead: number | null;
  activeSection: ClassroomSection | null;
  cues: NoteCue[];
}

export interface AskOptions {
  level?: string;
  strategy?: string;
  focusText?: string;
  concept?: string;
  playhead?: number | null;
  term?: string;
  anchor?: import("../services/chat").ChatMessage | null;
  bubbleLabel?: string;
  /** Cropped screenshot chosen by the learner; sent straight to the vision model. */
  image?: string;
}