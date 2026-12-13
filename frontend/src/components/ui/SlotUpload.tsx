/** 单个素材上传位（图片 / 视频 / 音频），视频页与换人页共用。 */
import { useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { libraryApi } from "@/api/endpoints";
import type { UploadResponse } from "@/api/types";

export function SlotUpload({ label, value, accept, onChange, wide = false }: {
  label: string;
  value: UploadResponse | null;
  accept: string;
  onChange: (v: UploadResponse | null) => void;
  /** 视频预览用更宽的格子 */
  wide?: boolean;
}) {
  const ref = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const style = wide ? { width: 200, height: 120 } : undefined;
  return (
    <div className="slot">
      <div className="muted" style={{ fontSize: 12.5, marginBottom: 6 }}>{label}</div>
      {value ? (
        <div className="ref-tile" style={style}>
          {value.media_type === "image" ? (
            <img src={mediaUrl(value.url)} alt="" />
          ) : value.media_type === "video" ? (
            <video src={mediaUrl(value.url)} muted playsInline style={{ width: "100%", height: "100%", objectFit: "cover" }} />
          ) : (
            <span className="ref-audio">♪ {value.orig_name}</span>
          )}
          <button className="x" onClick={() => onChange(null)} aria-label="移除">×</button>
        </div>
      ) : (
        <label className="ref-tile ref-add" style={style}>
          {busy ? "上传中…" : "＋\n选择文件"}
          <input
            ref={ref}
            type="file"
            accept={accept}
            hidden
            onChange={async (e) => {
              const f = e.target.files?.[0];
              if (!f) return;
              setBusy(true);
              setErr("");
              try {
                onChange(await libraryApi.upload(f));
              } catch (ex) {
                setErr(ex instanceof Error ? ex.message : "上传失败");
              } finally {
                setBusy(false);
                if (ref.current) ref.current.value = "";
              }
            }}
          />
        </label>
      )}
      {err && <div className="muted" style={{ fontSize: 12, marginTop: 4, color: "var(--danger, #e5484d)" }}>{err}</div>}
    </div>
  );
}
