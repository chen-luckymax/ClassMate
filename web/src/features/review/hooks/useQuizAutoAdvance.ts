import { useCallback, useEffect, useRef } from "react";

/** 答对后先让用户看一眼绿色结果，再自动跳到下一题。 */
export const AUTO_ADVANCE_DELAY_MS = 650;

/** 小测自动跳题定时器：统一处理取消、离开页面清理和单次调度。 */
export function useAutoAdvance() {
  const timer = useRef<number | null>(null);

  const cancel = useCallback(() => {
    if (timer.current !== null) {
      window.clearTimeout(timer.current);
      timer.current = null;
    }
  }, []);

  useEffect(() => cancel, [cancel]);

  const schedule = useCallback(
    (run: () => void) => {
      cancel();
      timer.current = window.setTimeout(() => {
        timer.current = null;
        run();
      }, AUTO_ADVANCE_DELAY_MS);
    },
    [cancel],
  );

  return { cancel, schedule };
}