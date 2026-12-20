import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  fetchLearnerMe,
  fetchNote,
  type LearnerMe,
  type Note,
} from "../../../shared/api/client";
import {
  isCleanConcept,
  readClassroomNote,
  type ClassroomSection,
  type ConceptEntry,
} from "../services/noteModel";

interface UseClassroomSessionOptions {
  runId: string | null;
  initialPlayhead?: number | null;
}

export function useClassroomSession({ runId, initialPlayhead }: UseClassroomSessionOptions) {
  const [note, setNote] = useState<Note | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<{ message: string; detail: string } | null>(null);
  const [learner, setLearner] = useState<LearnerMe | null>(null);
  const [playhead, setPlayhead] = useState<number | null>(null);
  const [activeSectionId, setActiveSectionId] = useState<string>("");
  const [concept, setConcept] = useState("");
  const [reloadToken, setReloadToken] = useState(0);

  const reload = useCallback(() => setReloadToken((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    setNote(null);
    setLearner(null);
    setLoadError(null);
    setPlayhead(null);
    setActiveSectionId("");
    setConcept("");
    setLoading(Boolean(runId));
    if (!runId) return () => controller.abort();
    fetchNote(runId, controller.signal)
      .then((payload) => {
        if (controller.signal.aborted) return;
        setNote(payload);
        setLoading(false);
        const sections = payload.sections ?? [];
        const first = sections[0];
        if (!first) return;
        const targetT = initialPlayhead != null && Number.isFinite(initialPlayhead) ? initialPlayhead : null;
        // Review entries are timed=false with start=end=0; they must never be
        // matched as the section containing playhead 0.
        const timedSections = sections.filter((section) => section.timed);
        const containing =
          targetT != null && timedSections.length
            ? [...timedSections].reverse().find((section) => section.start <= targetT)
            : undefined;
        setPlayhead(targetT ?? first.start);
        setActiveSectionId((containing ?? first).id);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        setLoadError({
          message: err instanceof Error ? err.message : "笔记加载失败",
          detail:
            err instanceof ApiError
              ? [err.code, err.status ? `HTTP ${err.status}` : ""].filter(Boolean).join(" · ")
              : "",
        });
      });
    fetchLearnerMe(controller.signal)
      .then((payload) => {
        if (!controller.signal.aborted) setLearner(payload);
      })
      .catch(() => {
        /* learner summary is optional context */
      });
    return () => controller.abort();
  }, [runId, reloadToken, initialPlayhead]);

  const classroomNote = useMemo(() => readClassroomNote(note), [note]);
  const sections = useMemo<ClassroomSection[]>(() => classroomNote.sections, [classroomNote]);
  const activeSection = useMemo(
    () => sections.find((section) => section.id === activeSectionId) ?? null,
    [activeSectionId, sections],
  );

  const conceptEntries = useMemo<ConceptEntry[]>(() => {
    const entries: ConceptEntry[] = classroomNote.glossary.map((item) => ({
      key: item.term,
      name: item.term,
      explanation: item.explanation,
      mastery: item.mastery,
      source: "glossary",
    }));
    for (const raw of learner?.concepts ?? []) {
      const name = String(raw.name ?? raw.concept ?? "").trim();
      if (!isCleanConcept(name)) continue;
      if (entries.some((entry) => entry.name === name)) continue;
      const mastery = Number(raw.mastery ?? raw.strength ?? 0);
      entries.push({
        key: name,
        name,
        explanation: "",
        mastery: mastery,
        source: "concept",
      });
    }
    return entries.slice(0, 8);
  }, [classroomNote, learner]);

  return {
    note,
    classroomNote,
    loading,
    loadError,
    learner,
    setLearner,
    playhead,
    setPlayhead,
    activeSectionId,
    setActiveSectionId,
    concept,
    setConcept,
    sections,
    activeSection,
    conceptEntries,
    reload,
  };
}
