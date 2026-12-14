/** 任务队列：左 1/3 当前队列，右 2/3 历史批次（与旧版布局一致）。 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { mediaUrl } from "@/api/client";
import { batchApi, taskApi } from "@/api/endpoints";
import type { BatchItem } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ProgressBar } from "@/components/ui/ProgressBar";
import { StatusChip } from "@/components/ui/StatusChip";
import { useBatch, useBatchList, useCurrentBatch } from "@/hooks/queries";
import { kindLabel } from "@/lib/format";

function JobCard({ it, batchId }: { it: BatchItem; batchId: string }) {
  const qc = useQueryClient();
  const refresh = () => void qc.invalidateQueries({ queryKey: ["batch"] });
  const cancel = useMutation({
    mutationFn: () => (it.status === "running" ? taskApi.cancel() : batchApi.cancel(it.id)),
    onSuccess: refresh,
  });
  const retry = useMutation({ mutationFn: () => batchApi.retry([it.id]), onSuccess: refresh });
  const del = useMutation({ mutationFn: () => batchApi.deleteItem(it.id, batchId), onSuccess: refresh });
  const prompt = String(it.params?.prompt ?? "");
  return (
    <div className="job">
      <div className="row">
        <StatusChip status={it.status} />
        <span className={`chip ${it.source === "mcp" ? "mcp" : ""}`}>{it.source === "mcp" ? "MCP" : "本地"}</span>
        <span className="chip">{kindLabel[it.kind ?? ""] ?? it.kind}</span>
        <strong style={{ fontSize: 13 }}>{it.label}</strong>
        <span className="spacer" />
        {it.elapsed ? <span className="muted" style={{ fontSize: 12 }}>{it.elapsed}s</span> : null}
      </div>
      {prompt && (
        <div className="muted" style={{ fontSize: 12, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={prompt}>
          {prompt}
        </div>
      )}
      {it.status === "running" && (
        <>
          <ProgressBar value={it.progress} />
          <span className="muted" style={{ fontSize: 12 }}>
            {it.progress_stage} · {it.progress}%
          </span>
        </>
      )}
      {it.error && <div className="error-box">{it.error}</div>}
      <div className="row">
        {(it.status === "running" || it.status === "queued") && (
          <button className="btn sm danger" onClick={() => cancel.mutate()}>⏹ 停止</button>
        )}
        {it.result && it.result_exists && (
          <a className="btn sm" href={mediaUrl(it.result.url)} target="_blank" rel="noreferrer">▶ 查看成片</a>
        )}
        {(it.status === "done" || it.status === "failed" || it.status === "cancelled") && (
          <>
            <button className="btn sm" onClick={() => retry.mutate()}>🔁 重新生成</button>
            <button className="btn sm danger" onClick={() => del.mutate()}>🗑 删除</button>
          </>
        )}
      </div>
    </div>
  );
}

function CurrentQueue() {
  const { data } = useCurrentBatch();
  const active = data?.items.filter((i) => i.status === "running" || i.status === "queued") ?? [];
  return (
    <Card title="当前队列" extra={active.length > 1 && <button className="btn sm danger" onClick={() => void batchApi.cancel()}>停止整批</button>}>
      {active.length ? active.map((it) => <JobCard key={it.id} it={it} batchId={data!.batch_id} />) : <div className="empty">队列空闲（单 GPU 串行执行，提交后按顺序排队）</div>}
    </Card>
  );
}

function BatchDetail({ batchId }: { batchId: string }) {
  const { data } = useBatch(batchId);
  if (!data) return <div className="empty">加载中…</div>;
  return (
    <div style={{ padding: 12 }}>
      {data.items.map((it) => (
        <JobCard key={it.id} it={it} batchId={batchId} />
      ))}
    </div>
  );
}

function History() {
  const [status, setStatus] = useState("");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState("");
  const { data, fetchNextPage, hasNextPage, isFetchingNextPage } = useBatchList({ status, q });
  const rows = data?.pages.flatMap((p) => p.batches) ?? [];
  return (
    <Card
      title={`历史任务（${data?.pages[0]?.total ?? 0}）`}
      extra={
        <div className="row">
          <input placeholder="搜索批次号 / 提示词" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 200 }} />
          <select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">全部状态</option>
            <option value="done">已完成</option>
            <option value="running">进行中</option>
            <option value="failed">失败</option>
            <option value="cancelled">已取消</option>
          </select>
        </div>
      }
    >
      {rows.length === 0 && <div className="empty">暂无历史任务</div>}
      {rows.map((b) => (
        <div key={b.batch_id}>
          <div className={`batch-row ${open === b.batch_id ? "open" : ""}`} onClick={() => setOpen(open === b.batch_id ? "" : b.batch_id)}>
            <span>
              <strong>{b.batch_id}</strong> {b.is_current && <span className="chip running">当前</span>}
            </span>
            <span className="muted">{b.created_at}</span>
            <span className="muted">
              共 {b.total} · 完成 {b.done} · 失败 {b.failed}
            </span>
            <StatusChip status={b.status} />
          </div>
          {open === b.batch_id && <BatchDetail batchId={b.batch_id} />}
        </div>
      ))}
      {hasNextPage && (
        <div style={{ textAlign: "center", marginTop: 12 }}>
          <button className="btn" disabled={isFetchingNextPage} onClick={() => void fetchNextPage()}>
            {isFetchingNextPage ? "加载中…" : "加载更多"}
          </button>
        </div>
      )}
    </Card>
  );
}

export function QueuePage() {
  return (
    <>
      <h2 className="page-title">📋 任务队列</h2>
      <div className="queue-layout">
        <CurrentQueue />
        <History />
      </div>
    </>
  );
}
