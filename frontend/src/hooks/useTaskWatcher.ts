/** 监听任务从 running → 结束 的边沿，触发作品库 / 队列刷新与回调。 */
import { useEffect, useRef } from "react";
import type { TaskState } from "@/api/types";
import { useInvalidateAfterTask, useTask } from "./queries";

export function useTaskWatcher(onFinish?: (t: TaskState) => void) {
  const { data } = useTask();
  const prev = useRef<boolean | undefined>(undefined);
  const invalidate = useInvalidateAfterTask();
  useEffect(() => {
    if (!data) return;
    if (prev.current === true && !data.running) {
      invalidate();
      onFinish?.(data);
    }
    prev.current = data.running;
  }, [data, invalidate, onFinish]);
  return data;
}
