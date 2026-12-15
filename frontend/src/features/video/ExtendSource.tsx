/**
 * 视频续写的原视频：上传一段，或从作品库挑一段已有成片（视频 / 换人作品）。
 * 作品库条目只有 URL（/outputs/videos/x.mp4），直接当 path 交给后端，由 engine/extend.py 安全换成本地路径。
 */
import { useState } from "react";
import { mediaUrl } from "@/api/client";
import type { UploadResponse } from "@/api/types";
import { SlotUpload } from "@/components/ui/SlotUpload";
import { useLibrary } from "@/hooks/queries";

export function ExtendSource({
  value,
  onChange,
}: {
  value: UploadResponse | null;
  onChange: (v: UploadResponse | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const lib = useLibrary();
  const videos = (lib.data?.pages ?? [])
    .flatMap((p) => p.items)
    .filter(
      (it) =>
        (it.kind === "video" || it.kind === "swap") &&
        !it.name.endsWith("_orig_ref.mp4"),
    );
  return (
    <div>
      <div className="row" style={{ gap: 16, alignItems: "flex-start" }}>
        <SlotUpload
          label="要续写的原视频（会接着它的结尾往下拍）"
          value={value}
          accept="video/*"
          wide
          onChange={onChange}
        />
        <div style={{ paddingTop: 22 }}>
          <button className="btn sm" onClick={() => setOpen(!open)}>
            🗂 {open ? "收起作品库" : "从作品库选"}
          </button>
        </div>
      </div>
      {open && (
        <div style={{ marginTop: 10 }}>
          {videos.length === 0 ? (
            <div className="muted" style={{ fontSize: 12.5 }}>
              {lib.isLoading ? "读取作品库…" : "作品库里还没有视频"}
            </div>
          ) : (
            <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
              {videos.map((it) => (
                <button
                  key={it.url}
                  className={`ref-tile ${value?.url === it.url ? "active" : ""}`}
                  style={{
                    width: 132,
                    height: 80,
                    padding: 0,
                    overflow: "hidden",
                  }}
                  title={`${it.name}${it.duration ? ` · ${it.duration} 秒` : ""}`}
                  onClick={() => {
                    onChange({
                      ok: true,
                      path: it.url,
                      url: it.url,
                      filename: it.name,
                      orig_name: it.name,
                      media_type: "video",
                      meta: {},
                    });
                    setOpen(false);
                  }}
                >
                  <img
                    src={mediaUrl(it.thumb_url)}
                    alt={it.name}
                    style={{
                      width: "100%",
                      height: "100%",
                      objectFit: "cover",
                    }}
                  />
                </button>
              ))}
              {lib.hasNextPage && (
                <button
                  className="btn sm"
                  disabled={lib.isFetchingNextPage}
                  onClick={() => void lib.fetchNextPage()}
                >
                  {lib.isFetchingNextPage ? "加载中…" : "更多"}
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
