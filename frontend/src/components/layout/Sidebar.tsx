import { NavLink } from "react-router-dom";
import { systemApi } from "@/api/endpoints";
import { useCurrentBatch } from "@/hooks/queries";

const NAV = [
  { to: "/", ico: "🏠", label: "工作台", end: true },
  { to: "/image", ico: "🎨", label: "图片生成" },
  { to: "/video", ico: "🎬", label: "视频生成" },
  { to: "/swap", ico: "🎭", label: "视频换人" },
  { to: "/queue", ico: "📋", label: "任务队列", badge: true },
  { to: "/library", ico: "🗂️", label: "作品库" },
];

function QueueBadge() {
  const { data } = useCurrentBatch();
  const n = data?.items.filter((i) => i.status === "queued" || i.status === "running").length ?? 0;
  return n ? <span className="badge">{n}</span> : null;
}

export function Sidebar() {
  return (
    <nav className="sidebar">
      {NAV.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.end} className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
          <span className="ico">{n.ico}</span>
          <span>
            {n.label} {n.badge && <QueueBadge />}
          </span>
        </NavLink>
      ))}
      <div className="bottom">
        <button className="nav-item" style={{ border: 0, background: "transparent", cursor: "pointer" }} onClick={() => void systemApi.openFolder()}>
          <span className="ico">📂</span>
          <span>作品夹</span>
        </button>
        <NavLink to="/settings" className={({ isActive }) => `nav-item ${isActive ? "active" : ""}`}>
          <span className="ico">⚙️</span>
          <span>设置</span>
        </NavLink>
      </div>
    </nav>
  );
}
