import { systemApi } from "@/api/endpoints";
import { usePerformance, useStatus } from "@/hooks/queries";
import { gb, pct } from "@/lib/format";
import { getShell } from "@/lib/shell";
import { useUiStore } from "@/stores/ui";

const shell = getShell();

function EnvPill() {
  const { data, isLoading } = useStatus();
  if (isLoading || !data) return <span className="env-pill">检测环境中…</span>;
  const gpu = data.env.driver.gpu_name || data.env.doctor.gpu_name;
  const vram = data.env.driver.vram_total_gb || data.env.doctor.vram_total_gb;
  const ready = data.env.tela_exe_ok && data.env.cublas_ok && data.models.exists;
  return (
    <span className={`env-pill ${ready ? "ok" : "warn"}`}>
      <i className="dot" />
      {gpu ? `${gpu}${vram ? `（${Math.round(vram)}G）` : ""}` : "未检测到 NVIDIA 显卡"} · {ready ? "环境与模型齐备" : "环境未就绪"}
    </span>
  );
}

function PerfBar() {
  const { data } = usePerformance();
  const items = [
    { k: "CPU", v: pct(data?.cpu.percent), p: data?.cpu.percent ?? 0 },
    { k: "显存", v: `${gb(data?.vram.used_gb)}/${gb(data?.vram.total_gb, 0)}G`, p: data?.vram.percent ?? 0 },
    { k: "内存", v: `${gb(data?.memory.used_gb, 0)}/${gb(data?.memory.total_gb)}G`, p: data?.memory.percent ?? 0 },
  ];
  return (
    <div className="perf no-drag" title="每 3 秒刷新">
      {items.map((it) => (
        <div className="perf-item" key={it.k}>
          {it.k} {it.v}
          <div className="perf-bar">
            <i style={{ width: `${it.p}%` }} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function TopBar() {
  const { theme, toggleTheme } = useUiStore();
  return (
    <header className="topbar">
      <div className="brand">
        <img src="/app-icon.png" alt="TMH3 Studio" />
        <span>
          <b className="brand-accent">TMH3</b> Studio
        </span>
      </div>
      <EnvPill />
      <span className="spacer" />
      <PerfBar />
      <button className="btn sm" title="清理生成缓存" onClick={() => void systemApi.cleanCache()}>
        🧹
      </button>
      <button className="btn sm" title="卸载残留模型进程" onClick={() => void systemApi.unloadModels()}>
        ⏏
      </button>
      <button className="btn sm" title="切换明暗主题" onClick={toggleTheme}>
        {theme === "dark" ? "☀️" : "🌙"}
      </button>
      {shell && (
        <div className="row no-drag" style={{ gap: 4 }}>
          <button className="btn sm" title="最小化" onClick={shell.minimize}>—</button>
          <button className="btn sm" title="最大化" onClick={shell.toggleMaximize}>▢</button>
          <button className="btn sm danger" title="关闭" onClick={shell.close}>✕</button>
        </div>
      )}
    </header>
  );
}
