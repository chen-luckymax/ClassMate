import { useEffect, useRef } from "react";
import type { Today } from "../shared/api/client";

interface LaunchTarget {
  runId: string;
  title: string;
  course: string;
}

function readLaunchTarget(): { runId: string; t: number | null } | null {
  if (typeof window === "undefined") return null;
  const params = new URLSearchParams(window.location.search);
  const runId = (params.get("run") || "").trim();
  if (!runId) return null;
  const rawT = Number(params.get("t"));
  return { runId, t: Number.isFinite(rawT) && rawT >= 0 ? rawT : null };
}

export function useLaunchTarget(
  today: Today | null,
  openClassroom: (target: LaunchTarget, playhead: number | null) => void,
) {
  const launchTarget = useRef(readLaunchTarget());
  const applied = useRef(false);

  useEffect(() => {
    if (!today || applied.current || !launchTarget.current) return;
    applied.current = true;
    const target = launchTarget.current;
    let title = target.runId;
    let course = "";
    for (const item of today.courses ?? []) {
      const episode = (item.episodes ?? []).find((ep) => ep.run_id === target.runId);
      if (episode) {
        title = episode.title || title;
        course = item.title || "";
        break;
      }
    }
    openClassroom({ runId: target.runId, title, course }, target.t);
  }, [openClassroom, today]);
}