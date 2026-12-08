/**
 * 多参素材托盘：上传 / 拖拽排序 / ↑↓ 微调 / 删除 / 每段视频单独设分辨率。
 * 顺序即编号：图片 <Picture N>、视频 <Video N>、音频 <Audio N>，原样作为 tela 的 --ref 顺序。
 */
import { useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { libraryApi } from "@/api/endpoints";
import type { EngineCapabilities } from "@/api/types";
import { type RefItem, refTags, useVideoDraft } from "@/stores/videoDraft";

const VIDEO_MP = [
  { v: "", label: "自动（0.23MP）" },
  { v: "0.23mp", label: "0.23MP · 省显存" },
  { v: "0.5mp", label: "0.5MP · 细节更多" },
  { v: "0.92mp", label: "0.92MP · 高清（吃显存）" },
];

function fmtDur(meta: Record<string, unknown>): string {
  const d = Number(meta?.duration ?? 0);
  return d > 0 ? `${d.toFixed(1)}s` : "";
}

export function RefTray({ caps, onInsert }: { caps?: EngineCapabilities; onInsert: (tag: string) => void }) {
  const d = useVideoDraft();
  const fileRef = useRef<HTMLInputElement>(null);
  const [uploading, setUploading] = useState(false);
  const [dragFrom, setDragFrom] = useState<number | null>(null);
  const [notice, setNotice] = useState("");

  const maxVideos = caps?.max_ref_videos ?? 16;
  const maxImages = caps?.max_ref_images ?? 12;
  const nVideo = d.refs.filter((r) => r.media_type === "video").length;
  const nImage = d.refs.filter((r) => r.media_type === "image").length;
  const tags = refTags(d.refs);

  async function onFiles(files: FileList | null) {
    if (!files?.length) return;
    setUploading(true);
    setNotice("");
    try {
      const uploaded = await Promise.all(Array.from(files).map((f) => libraryApi.upload(f)));
      const cur = [...useVideoDraft.getState().refs];
      let v = cur.filter((r) => r.media_type === "video").length;
      let im = cur.filter((r) => r.media_type === "image").length;
      let skipped = 0;
      for (const u of uploaded) {
        if (u.media_type === "video" && v >= maxVideos) { skipped++; continue; }
        if (u.media_type === "image" && im >= maxImages) { skipped++; continue; }
        if (u.media_type === "video") v++;
        if (u.media_type === "image") im++;
        cur.push({ ...u, mp: "" });
      }
      d.set({ refs: cur });
      if (skipped) setNotice(`已达上限（视频 ${maxVideos} 段 / 图片 ${maxImages} 张），跳过 ${skipped} 个文件`);
    } catch (e) {
      setNotice(e instanceof Error ? e.message : String(e));
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  const patch = (i: number, p: Partial<RefItem>) => d.set({ refs: d.refs.map((r, j) => (j === i ? { ...r, ...p } : r)) });

  return (
    <div>
      <div className="row muted" style={{ fontSize: 12.5, marginBottom: 8 }}>
        <span>
          图片 {nImage}/{maxImages} · 视频 {nVideo}/{maxVideos} · 音频 {d.refs.length - nImage - nVideo}
        </span>
        <span className="spacer" />
        <span>拖动卡片调整顺序，点标签插入提示词</span>
      </div>
      {nVideo >= 2 && (
        <div className="hint" style={{ marginBottom: 8 }}>
          🎞 多段参考视频：每段保留自己的比例和原声（&lt;Audio j&gt;），默认 AI 生成音轨。段数越多越吃显存，16GB 建议 ≤ 3 段、每段 0.23MP。
        </div>
      )}
      <div className="ref-list">
        {d.refs.map((r, i) => (
          <div
            key={r.path}
            className={`ref-row ${dragFrom === i ? "dragging" : ""}`}
            draggable
            onDragStart={() => setDragFrom(i)}
            onDragEnd={() => setDragFrom(null)}
            onDragOver={(e) => e.preventDefault()}
            onDrop={() => {
              if (dragFrom !== null) d.moveRef(dragFrom, i);
              setDragFrom(null);
            }}
          >
            <span className="ref-handle" title="拖动排序">⋮⋮</span>
            <div className="ref-thumb">
              {r.media_type === "image" && <img src={mediaUrl(r.url)} alt="" />}
              {r.media_type === "video" && <img src={mediaUrl(`/api/thumb?url=${encodeURIComponent(r.url)}`)} alt="" />}
              {r.media_type === "audio" && <span className="ref-audio">♪</span>}
            </div>
            <div className="ref-info">
              <button className={`tag-btn tag-${r.media_type}`} onClick={() => onInsert(tags[i] ?? "")} title="插入到提示词">
                {tags[i]}
              </button>
              <div className="muted ellipsis" style={{ fontSize: 12 }} title={r.orig_name}>
                {r.orig_name} {r.media_type === "video" && fmtDur(r.meta)}
              </div>
            </div>
            {r.media_type !== "video" && <span />}
            {r.media_type === "video" && (
              <select className="sm" value={r.mp} onChange={(e) => patch(i, { mp: e.target.value })} title="这段参考视频送入模型的分辨率">
                {VIDEO_MP.map((m) => (
                  <option key={m.v} value={m.v}>
                    {m.label}
                  </option>
                ))}
              </select>
            )}
            <div className="ref-actions">
              <button className="btn sm" disabled={i === 0} onClick={() => d.moveRef(i, i - 1)} aria-label="上移">↑</button>
              <button className="btn sm" disabled={i === d.refs.length - 1} onClick={() => d.moveRef(i, i + 1)} aria-label="下移">↓</button>
              <button className="btn sm danger" onClick={() => d.set({ refs: d.refs.filter((_, j) => j !== i) })} aria-label="删除">×</button>
            </div>
          </div>
        ))}
      </div>
      <label className="btn block" style={{ marginTop: 10 }}>
        {uploading ? "上传中…" : "＋ 添加参考素材（图片 / 视频 / 音频，可多选）"}
        <input ref={fileRef} type="file" accept="image/*,video/*,audio/*" multiple hidden onChange={(e) => void onFiles(e.target.files)} />
      </label>
      {notice && <div className="hint warn" style={{ marginTop: 8 }}>{notice}</div>}
    </div>
  );
}
