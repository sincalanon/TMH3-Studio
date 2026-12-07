/** 生成页右侧：当前任务进度、成品预览、实时日志（各生成页复用） */
import { useState } from "react";
import { mediaUrl } from "@/api/client";
import type { MediaKind } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { useCancelTask, useCurrentBatch } from "@/hooks/queries";
import { useLogStream } from "@/hooks/useLogStream";
import { useTaskWatcher } from "@/hooks/useTaskWatcher";

export function LivePanel({ kind }: { kind: MediaKind }) {
  const task = useTaskWatcher();
  const { data: batch } = useCurrentBatch();
  const running = batch?.items.find((i) => i.status === "running");
  const cancel = useCancelTask();
  const [showLog, setShowLog] = useState(false);
  const { lines, hudStatus } = useLogStream(showLog || !!task?.running);

  const result = task?.last_result && task.last_result.kind === kind ? task.last_result : null;

  return (
    <Card
      title={result ? result.name : task?.running ? task.title : "预览"}
      extra={
        <div className="row">
          <button className="btn sm" onClick={() => setShowLog((v) => !v)}>
            🖥 {showLog ? "收起日志" : "完整日志"}
          </button>
          {result && (
            <a className="btn sm" href={mediaUrl(result.url)} download>
              💾 下载
            </a>
          )}
          {task?.running && (
            <button className="btn sm danger" onClick={() => cancel.mutate()}>
              ⏹ 停止
            </button>
          )}
        </div>
      }
    >
      {task?.running && (
        <div style={{ marginBottom: 12 }}>
          <div className="row muted" style={{ marginBottom: 6, fontSize: 12.5 }}>
            <span>{running?.progress_stage || "启动中"}</span>
            <span className="spacer" />
            <span>{running?.progress ?? 0}%</span>
          </div>
          <ProgressBar value={running?.progress ?? 0} />
          {hudStatus && <div className="muted" style={{ marginTop: 6, fontSize: 12, fontFamily: "var(--mono)" }}>{hudStatus}</div>}
        </div>
      )}
      {!task?.running && task?.last_error && <ErrorBox error={task.last_error} />}
      <div className="preview" style={{ marginTop: 12 }}>
        {result ? (
          result.kind === "image" ? (
            <img src={mediaUrl(result.url)} alt={result.name} />
          ) : (
            <video src={mediaUrl(result.url)} controls />
          )
        ) : (
          <span className="muted">{task?.running ? "生成中，完成后在这里展示成片…" : "成片会显示在这里，同时自动保存到 outputs 文件夹"}</span>
        )}
      </div>
      {showLog && <pre className="log-box" style={{ marginTop: 12 }}>{lines.join("\n")}</pre>}
    </Card>
  );
}
