import { useCallback } from "react";
import type { Course } from "../shared/api/client";

export interface ClassroomTarget {
  runId: string;
  title: string;
  course: string;
}

export function useOpenSource(
  courses: Course[],
  openClassroom: (target: ClassroomTarget, playhead: number | null) => void,
) {
  return useCallback(
    (runId: string) => {
      for (const course of courses) {
        const episode = course.episodes?.find((item) => item.run_id === runId);
        if (episode) {
          openClassroom({ runId, title: episode.title || runId, course: course.title }, null);
          return;
        }
      }
      openClassroom({ runId, title: runId, course: "" }, null);
    },
    [courses, openClassroom],
  );
}