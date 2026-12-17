/**
 * 首次配置向导（Phase 4）：① 硬件检测（显存档位 / 内存 / tela / 运行库）→ ② 模型目录（全新下载或关联 ComfyUI）
 * → ③ 下载与环境补齐（实时进度）→ ④ 完成。未完成时 AppShell 会自动带到这里；设置页可重新运行。
 * 主方向是 8 GB 及以下显卡：按档位把视频页默认分辨率 / 时长压到建议值以内，超分保持关闭。
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { settingsApi, setupApi } from "@/api/endpoints";
import type { HardwareReport } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { qk, useHardware, useTask } from "@/hooks/queries";
import { useLogStream } from "@/hooks/useLogStream";
import { useVideoDraft } from "@/stores/videoDraft";

const STEPS = ["检测硬件", "模型目录", "下载与环境", "完成"] as const;
const PLATO_IDS = ["qwen3vl_2b_plato", "plato_key_2b"];
const PLATO_GB = 4.3;
type Mode = "download" | "comfyui";

const SUPPORT_TEXT: Record<string, string> = {
  ok: "支持",
  source_build: "需自行编译 tela",
  unsupported: "不支持",
  unknown: "未识别",
};

function HardwareStep({ hw, onNext }: { hw: HardwareReport; onNext: () => void }) {
  const ok = (b: boolean) => <span className={`chip ${b ? "ok" : "failed"}`}>{b ? "正常" : "缺失"}</span>;
  return (
    <Card title="① 检测硬件">
      <dl className="kv">
        <dt>显卡</dt>
        <dd>
          {hw.gpu_name || "未检测到"} <span className={`chip ${hw.gpu_support === "ok" ? "ok" : "failed"}`}>{SUPPORT_TEXT[hw.gpu_support] ?? hw.gpu_support}</span>
        </dd>
        <dt>显存档位</dt>
        <dd>
          <b>{hw.vram_tier === "unknown" ? "未知" : hw.vram_tier}</b>（{hw.vram_total_gb} GB）· 自动显存上限 {hw.vram_budget === "auto" ? "不限（交给 tela）" : hw.vram_budget}
        </dd>
        <dt>内存</dt>
        <dd>{hw.ram_total_gb} GB</dd>
        <dt>tela</dt>
        <dd>
          {hw.tela_version || "未检测到"}
          {hw.tela_upgrade ? <span className="chip failed" style={{ marginLeft: 6 }}>建议升级到 {hw.tela_recommended}</span> : <span className="chip ok" style={{ marginLeft: 6 }}>推荐版本</span>}
        </dd>
        <dt>CUDA 运行库</dt>
        <dd>{ok(hw.cuda_ok)}{!hw.cuda_ok && <span className="muted"> 下载时自动补齐</span>}</dd>
        <dt>FFmpeg</dt>
        <dd>{ok(hw.ffmpeg_ok)}{!hw.ffmpeg_ok && <span className="muted"> 下载时自动补齐</span>}</dd>
        <dt>视频建议</dt>
        <dd>分辨率 ≤ {hw.video_max_res}p，时长 ≤ {hw.video_max_seconds} 秒，超分关闭</dd>
      </dl>
      {hw.warnings.length > 0 && (
        <div className="hint warn" style={{ marginTop: 12 }}>
          {hw.warnings.map((w) => (
            <div key={w}>⚠ {w}</div>
          ))}
        </div>
      )}
      <div className="row" style={{ marginTop: 16 }}>
        <button className="btn primary" onClick={onNext}>下一步</button>
      </div>
    </Card>
  );
}

function FolderStep({
  hw, mode, setMode, path, setPath, plato, setPlato, onBack, onStart, starting, error,
}: {
  hw: HardwareReport; mode: Mode; setMode: (m: Mode) => void; path: string; setPath: (p: string) => void;
  plato: boolean; setPlato: (b: boolean) => void; onBack: () => void; onStart: () => void; starting: boolean; error: unknown;
}) {
  const pick = useMutation({ mutationFn: setupApi.pickFolder, onSuccess: (r) => r.path && setPath(r.path) });
  const missing = hw.bundle_models.filter((m) => !m.installed);
  const total = Math.round((hw.download_gb + (plato ? PLATO_GB : 0)) * 10) / 10;
  return (
    <Card title="② 模型目录">
      <div style={{ display: "grid", gap: 12, maxWidth: 680 }}>
        <div className="seg">
          <button className={mode === "download" ? "active" : ""} onClick={() => setMode("download")}>全新下载（推荐）</button>
          <button className={mode === "comfyui" ? "active" : ""} onClick={() => setMode("comfyui")}>关联已有 ComfyUI</button>
        </div>
        <div className="field">
          <label>{mode === "download" ? "模型存放文件夹（建议放在 NVMe 固态盘，路径不要有中文）" : "ComfyUI 目录或它的 models 目录"}</label>
          <div className="row">
            <input style={{ flex: 1 }} value={path} placeholder={mode === "download" ? "例如 D:\\TMH3-models" : "例如 D:\\ComfyUI"} onChange={(e) => setPath(e.target.value)} />
            <button className="btn" onClick={() => pick.mutate()} disabled={pick.isPending}>选择文件夹</button>
          </div>
        </div>
        {mode === "download" ? (
          <>
            <div className="hint">
              8G 以内显卡 INT4 全家桶：{missing.length ? missing.map((m) => `${m.name}（${m.size_gb} GB）`).join("、") : "已全部就位"}
            </div>
            <label className="row">
              <input type="checkbox" checked={plato} onChange={(e) => setPlato(e.target.checked)} />
              同时下载「极省内存」2B 文本编码器 + Plato Key（约 {PLATO_GB} GB，内存 12 GB 以下时推荐）
            </label>
            <div className="muted">共需下载约 {total} GB；魔搭优先，失败自动切 HF 镜像，支持断点续传。</div>
          </>
        ) : (
          <div className="hint">会把 ComfyUI 里已有的 MiniMax-H3 模型硬链接到 Studio 识别的位置，不占额外空间；缺的模型之后可在模型管家补。</div>
        )}
        <ErrorBox error={error} />
        <div className="row">
          <button className="btn" onClick={onBack}>上一步</button>
          <button className="btn primary" onClick={onStart} disabled={!path.trim() || starting}>
            {mode === "download" ? "开始下载" : "关联并检查"}
          </button>
        </div>
      </div>
    </Card>
  );
}

function RunStep({ onDone }: { onDone: () => void }) {
  const { data: task } = useTask();
  const { lines } = useLogStream(true);
  const finished = task && !task.running;
  return (
    <Card title="③ 下载与环境">
      <div style={{ display: "grid", gap: 10 }}>
        <div className="row">
          <span className={`chip ${task?.running ? "running" : task?.last_error ? "failed" : "ok"}`}>
            {task?.running ? "进行中" : task?.last_error ? "未完成" : "完成"}
          </span>
          <span className="muted">{task?.running ? task.progress_text || task.title : task?.title}</span>
        </div>
        {finished && task?.last_error && <ErrorBox error={`${task.last_error}（可回到上一步重新点击，已下载的文件会自动跳过）`} />}
        <pre className="log-box">{lines.slice(-200).join("\n")}</pre>
        <div className="row">
          <button className="btn primary" onClick={onDone} disabled={!finished}>{task?.last_error ? "先跳过，稍后在模型管家补" : "下一步"}</button>
        </div>
      </div>
    </Card>
  );
}

export function SetupWizard() {
  const { data: hw, error: hwError, refetch } = useHardware();
  const qc = useQueryClient();
  const nav = useNavigate();
  const [step, setStep] = useState(0);
  const [mode, setMode] = useState<Mode>("download");
  const [path, setPath] = useState("");
  const [plato, setPlato] = useState(false);
  const setVideo = useVideoDraft((s) => s.set);
  const video = useVideoDraft();

  useEffect(() => {
    if (!hw) return;
    if (hw.models_dir && !path) setPath(hw.models_dir);
    setPlato(hw.suggested_text_encoder === "plato_2b");
    // 只在首次拿到检测结果时初始化
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hw?.gpu_name, hw?.models_dir]);

  const applyDefaults = async (h: HardwareReport, withPlato: boolean) => {
    await settingsApi.save({ vram_policy: "auto", text_encoder_mode: withPlato ? "plato_2b" : "auto" });
    setVideo({
      res: Math.min(video.res, h.video_max_res),
      seconds: Math.min(video.seconds, h.video_max_seconds),
      upscale: "off",
    });
  };

  const start = useMutation({
    mutationFn: async () => {
      if (!hw) return;
      if (mode === "comfyui") {
        await setupApi.comfyui(path.trim());
        await applyDefaults(hw, false);
        return "comfyui";
      }
      await setupApi.newbie(path.trim());
      const ids = hw.bundle_models.filter((m) => !m.installed).map((m) => m.id);
      if (plato) ids.push(...PLATO_IDS);
      await applyDefaults(hw, plato);
      await setupApi.downloadModels(ids); // 先自检补齐 CUDA / FFmpeg，再逐个下载
      return "download";
    },
    onSuccess: (kind) => {
      void qc.invalidateQueries({ queryKey: qk.status });
      setStep(kind === "comfyui" ? 3 : 2);
    },
  });

  const finish = useMutation({
    mutationFn: () => settingsApi.save({ onboarding_done: true }),
    onSuccess: async () => {
      await qc.invalidateQueries({ queryKey: qk.status });
      await qc.invalidateQueries({ queryKey: qk.hardware });
      nav("/");
    },
  });

  return (
    <>
      <h2 className="page-title">🧭 首次配置</h2>
      <div className="seg" style={{ marginBottom: 16 }}>
        {STEPS.map((s, i) => (
          <button key={s} className={step === i ? "active" : ""} disabled={i > step} onClick={() => i < step && setStep(i)}>
            {i + 1}. {s}
          </button>
        ))}
      </div>
      {hwError && <ErrorBox error={hwError} />}
      {!hw && !hwError && <div className="muted">正在检测显卡与运行环境…</div>}
      {hw && step === 0 && <HardwareStep hw={hw} onNext={() => setStep(1)} />}
      {hw && step === 1 && (
        <FolderStep hw={hw} mode={mode} setMode={setMode} path={path} setPath={setPath} plato={plato} setPlato={setPlato}
          onBack={() => setStep(0)} onStart={() => start.mutate()} starting={start.isPending} error={start.error} />
      )}
      {step === 2 && <RunStep onDone={() => { void refetch(); setStep(3); }} />}
      {hw && step === 3 && (
        <Card title="④ 完成">
          <div style={{ display: "grid", gap: 10 }}>
            <div>已按 {hw.vram_tier === "unknown" ? "检测结果" : `${hw.vram_tier} 显卡`} 配好：显存策略「自动」{hw.vram_budget !== "auto" && `（上限 ${hw.vram_budget}）`}，视频默认不超过 {hw.video_max_res}p / {hw.video_max_seconds} 秒，超分关闭。</div>
            <div className="muted">这些都能在『设置 → 常用』里改，也可以随时重新运行本向导。</div>
            <div className="row">
              <button className="btn primary" onClick={() => finish.mutate()} disabled={finish.isPending}>开始创作</button>
            </div>
            <ErrorBox error={finish.error} />
          </div>
        </Card>
      )}
      {step < 3 && (
        <div className="row" style={{ marginTop: 16 }}>
          <button className="btn sm" onClick={() => finish.mutate()}>跳过向导</button>
        </div>
      )}
    </>
  );
}
