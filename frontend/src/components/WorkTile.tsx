import { mediaUrl } from "@/api/client";
import type { LibraryItem } from "@/api/types";
import { kindLabel } from "@/lib/format";

export function WorkTile({ item, onOpen }: { item: LibraryItem; onOpen?: (it: LibraryItem) => void }) {
  const isVideo = item.kind !== "image";
  return (
    <div className="work" onClick={() => onOpen?.(item)}>
      <div className="thumb">
        <img src={mediaUrl(item.thumb_url || item.url)} alt={item.name} loading="lazy" />
      </div>
      <span className="kind-ico">{isVideo ? `▶ ${item.duration ? `${item.duration}s` : ""}` : "🖼"}</span>
      <div className="meta">
        <span className={isVideo ? "" : "muted"}>{kindLabel[item.kind] ?? item.kind}</span>
        <span className="muted">{item.time_str}</span>
      </div>
    </div>
  );
}
