import { useEffect, useRef } from "react";
import { postStudyHeartbeat } from "../api/client";

export type StudySource = "classroom" | "review" | "quiz" | "other";

/**
 * 小测进行中由 QuizCard 覆盖上报来源；其余页面按 App 传入的 baseSource。
 * 模块级可变注册是为了避免 ReviewPage 与 QuizCard 各挂一个计时器造成重复计时。
 */
export const studySourceOverride: { current: StudySource | null } = { current: null };

const CLIENT_ID_KEY = "classmate.study.client_id";
const IDLE_LIMIT_MS = 2 * 60 * 1000;
const ACTIVITY_EVENTS: (keyof WindowEventMap)[] = [
  "pointerdown",
  "keydown",
  "touchstart",
  "wheel",
  "scroll",
];

function heartbeatInterval(): number {
  const override = (globalThis as { __CLASSMATE_HEARTBEAT_INTERVAL__?: number }).__CLASSMATE_HEARTBEAT_INTERVAL__;
  return typeof override === "number" && override > 1000 ? override : 12_000;
}

function readClientId(): string {
  try {
    const stored = window.localStorage.getItem(CLIENT_ID_KEY);
    if (stored) return stored;
    const id = `cm-${Math.random().toString(36).slice(2, 10)}-${Date.now().toString(36)}`;
    window.localStorage.setItem(CLIENT_ID_KEY, id);
    return id;
  } catch {
    return `cm-${Math.random().toString(36).slice(2, 10)}`;
  }
}

/**
 * 学习计时心跳：页面在前台且用户有活动时按间隔上报；
 * 切后台 / 页面离开 / 空闲超过 2 分钟时停拍并把余量 flush。
 * source 为 other 的页面不上报。
 */
export function useStudyHeartbeat(baseSource: StudySource): void {
  const clientIdRef = useRef("");
  const seqRef = useRef(0);
  const lastActiveRef = useRef(Date.now());
  const lastBeatRef = useRef(Date.now());
  const idleRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    const currentSource = (): StudySource => studySourceOverride.current ?? baseSource;
    if (currentSource() === "other") return undefined;
    if (!clientIdRef.current) clientIdRef.current = readClientId();

    const send = async (source: StudySource, keepalive: boolean) => {
      const now = Date.now();
      const elapsed = Math.max(1, Math.round((now - lastBeatRef.current) / 1000));
      lastBeatRef.current = now;
      seqRef.current += 1;
      try {
        await postStudyHeartbeat(
          { source, seconds: elapsed, client_id: clientIdRef.current, seq: seqRef.current },
          keepalive,
        );
      } catch {
        // 心跳失败不打断学习，下一拍再试。
      }
    };

    const tick = () => {
      if (document.hidden) return;
      const source = currentSource();
      if (source === "other") return;
      const idle = Date.now() - lastActiveRef.current > IDLE_LIMIT_MS;
      if (idle) {
        if (!idleRef.current) {
          idleRef.current = true;
          void send(source, true);
        }
        return;
      }
      idleRef.current = false;
      void send(source, false);
    };

    const markActive = () => {
      lastActiveRef.current = Date.now();
      if (idleRef.current) {
        idleRef.current = false;
        lastBeatRef.current = Date.now();
      }
    };

    const onVisibility = () => {
      if (document.hidden) {
        void send(currentSource(), true);
      } else {
        lastActiveRef.current = Date.now();
        lastBeatRef.current = Date.now();
        idleRef.current = false;
      }
    };

    const onPageHide = () => void send(currentSource(), true);

    timerRef.current = window.setInterval(tick, heartbeatInterval());
    ACTIVITY_EVENTS.forEach((event) => window.addEventListener(event, markActive, { passive: true }));
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onPageHide);

    return () => {
      if (timerRef.current !== null) window.clearInterval(timerRef.current);
      ACTIVITY_EVENTS.forEach((event) => window.removeEventListener(event, markActive));
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", onPageHide);
    };
  }, [baseSource]);
}
