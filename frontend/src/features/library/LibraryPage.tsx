/** 作品库：按日期分组 + 滚动到底自动加载 + 详情弹窗（左右切换）。 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { libraryApi } from "@/api/endpoints";
import type { LibraryItem } from "@/api/types";
import { WorkTile } from "@/components/WorkTile";
import { qk, useLibrary } from "@/hooks/queries";
import { dateGroupLabel, kindLabel } from "@/lib/format";

const DETAIL_FIELDS: [string, string][] = [
  ["model", "主模型"],
  ["seed", "种子"],
  ["steps", "采样步数"],
  ["lora", "LoRA"],
  ["size", "尺寸"],
  ["ratio", "画幅"],
  ["duration", "时长(秒)"],
  ["gen_seconds", "生成耗时(秒)"],
  ["size_mb", "文件大小(MB)"],
  ["start_time_str", "生成时间"],
];

function WorkDetail({ items, index, onClose, onMove }: { items: LibraryItem[]; index: number; onClose: () => void; onMove: (i: number) => void }) {
  const it = items[index]!;
  const qc = useQueryClient();
  const { data: info } = useQuery({ queryKey: ["work-info", it.url], queryFn: () => libraryApi.workInfo(it.url) });
  const del = useMutation({
    mutationFn: () => libraryApi.remove(it.kind, it.name),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: qk.library });
      onClose();
    },
  });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft" && index > 0) onMove(index - 1);
      if (e.key === "ArrowRight" && index < items.length - 1) onMove(index + 1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [index, items.length, onClose, onMove]);

  return (
    <div className="modal-mask" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="preview">
          {it.kind === "image" ? <img src={mediaUrl(it.url)} alt={it.name} /> : <video src={mediaUrl(it.url)} controls autoPlay />}
        </div>
        <div>
          <div className="row" style={{ marginBottom: 12 }}>
            <span className="chip">{kindLabel[it.kind]}</span>
            <strong style={{ wordBreak: "break-all" }}>{it.name}</strong>
          </div>
          <dl className="kv">
            {DETAIL_FIELDS.map(([k, label]) => {
              const v = info?.[k];
              return v !== undefined && v !== "" && v !== 0 ? (
                <div key={k} style={{ display: "contents" }}>
                  <dt>{label}</dt>
                  <dd>{String(v)}</dd>
                </div>
              ) : null;
            })}
          </dl>
          {info?.prompt ? (
            <>
              <div className="muted" style={{ margin: "14px 0 6px", fontSize: 12.5 }}>提示词</div>
              <div className="hint" style={{ whiteSpace: "pre-wrap", maxHeight: 260, overflow: "auto" }}>{String(info.prompt)}</div>
            </>
          ) : null}
          <div className="row" style={{ marginTop: 16 }}>
            <button className="btn" disabled={index === 0} onClick={() => onMove(index - 1)}>‹ 上一个</button>
            <button className="btn" disabled={index >= items.length - 1} onClick={() => onMove(index + 1)}>下一个 ›</button>
            <a className="btn" href={mediaUrl(it.url)} download>💾 下载</a>
            <span className="spacer" />
            <button className="btn danger" onClick={() => confirm("确定删除这个作品？源文件会被删除。") && del.mutate()}>🗑 删除</button>
          </div>
        </div>
      </div>
    </div>
  );
}

export function LibraryPage() {
  const { data, fetchNextPage, hasNextPage, isFetchingNextPage, isLoading } = useLibrary();
  const items = useMemo(() => data?.pages.flatMap((p) => p.items) ?? [], [data]);
  const groups = useMemo(() => {
    const m = new Map<string, { item: LibraryItem; idx: number }[]>();
    items.forEach((item, idx) => {
      const key = item.date_key ?? ""; // /api/library 每项都有 date_key；/api/gallery 没有
      const arr = m.get(key) ?? [];
      arr.push({ item, idx });
      m.set(key, arr);
    });
    return [...m.entries()];
  }, [items]);
  const [openIdx, setOpenIdx] = useState<number | null>(null);
  const sentinel = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = sentinel.current;
    if (!el) return;
    const io = new IntersectionObserver((es) => {
      if (es[0]?.isIntersecting && hasNextPage && !isFetchingNextPage) void fetchNextPage();
    });
    io.observe(el);
    return () => io.disconnect();
  }, [fetchNextPage, hasNextPage, isFetchingNextPage]);

  return (
    <>
      <h2 className="page-title">🗂️ 作品库 <span className="muted" style={{ fontSize: 14, fontWeight: 400 }}>共 {data?.pages[0]?.total ?? 0} 个</span></h2>
      {isLoading && <div className="empty">加载中…</div>}
      {!isLoading && items.length === 0 && <div className="empty">还没有作品，去生成第一张吧</div>}
      {groups.map(([key, arr]) => (
        <section key={key}>
          <div className="date-head">{dateGroupLabel(key)}</div>
          <div className="works-grid">
            {arr.map(({ item, idx }) => (
              <WorkTile key={item.url} item={item} onOpen={() => setOpenIdx(idx)} />
            ))}
          </div>
        </section>
      ))}
      <div ref={sentinel} style={{ height: 40 }}>
        {isFetchingNextPage && <div className="empty">加载更多…</div>}
      </div>
      {openIdx !== null && items[openIdx] && <WorkDetail items={items} index={openIdx} onClose={() => setOpenIdx(null)} onMove={setOpenIdx} />}
    </>
  );
}
