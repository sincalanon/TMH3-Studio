/** 订阅 /api/logs/stream（SSE）：实时日志 + tela HUD 预览状态行。 */
import { useEffect, useRef, useState } from "react";
import type { LogEvent } from "@/api/types";

const MAX_LINES = 600;

export function useLogStream(enabled = true) {
  const [lines, setLines] = useState<string[]>([]);
  const [hudStatus, setHudStatus] = useState("");
  const buf = useRef<string[]>([]);

  useEffect(() => {
    if (!enabled) return;
    const es = new EventSource("/api/logs/stream");
    let raf = 0;
    const flush = () => {
      raf = 0;
      setLines([...buf.current]);
    };
    es.onmessage = (e) => {
      const ev = JSON.parse(e.data as string) as LogEvent;
      if ("line" in ev) {
        buf.current.push(ev.line);
        if (buf.current.length > MAX_LINES) buf.current.splice(0, buf.current.length - MAX_LINES);
        if (!raf) raf = requestAnimationFrame(flush);
      } else if ("hud_status" in ev) {
        setHudStatus(ev.hud_status.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, ""));
      } else if ("clear_hud" in ev) {
        buf.current = [];
        setHudStatus("");
        if (!raf) raf = requestAnimationFrame(flush);
      }
    };
    return () => {
      es.close();
      if (raf) cancelAnimationFrame(raf);
    };
  }, [enabled]);

  return { lines, hudStatus };
}
