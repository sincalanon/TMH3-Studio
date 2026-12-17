/**
 * 设置中心：常用 / 方案库 / AI 识别 / MCP（状态、随应用启动、开机自启、日志查看）/ 版本。
 * 首次配置向导在 /setup；一键更新（Tauri updater）等签名密钥就绪后接入。
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { llmApi, mcpApi, settingsApi } from "@/api/endpoints";
import type { SettingsReq } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { qk, useMcpStatus, useStatus, useVersions } from "@/hooks/queries";
import { WorkflowLibrary } from "./WorkflowLibrary";

const TABS = ["常用", "方案库", "AI 识别", "MCP 配置", "版本"] as const;
type Tab = (typeof TABS)[number];

type VramPolicy = NonNullable<SettingsReq["vram_policy"]>;
const VRAM_POLICIES: readonly VramPolicy[] = ["auto", "quality", "speed", "low_vram"];
/** 配置文件里的值是自由字符串（旧版可能写过别的），不认识的按「自动」处理 */
const asVramPolicy = (v: string | null | undefined): VramPolicy =>
  VRAM_POLICIES.includes(v as VramPolicy) ? (v as VramPolicy) : "auto";

type RamBudget = NonNullable<SettingsReq["ram_budget"]>;
const RAM_BUDGETS: readonly RamBudget[] = ["auto", "8gb", "12gb", "16gb", "24gb"];
const asRamBudget = (v: string | null | undefined): RamBudget =>
  RAM_BUDGETS.includes(v as RamBudget) ? (v as RamBudget) : "auto";
type TextEncoderMode = NonNullable<SettingsReq["text_encoder_mode"]>;
const asTextEncoderMode = (v: string | null | undefined): TextEncoderMode => (v === "plato_2b" ? "plato_2b" : "auto");

function GeneralTab() {
  const { data } = useStatus();
  const qc = useQueryClient();
  const [form, setForm] = useState<SettingsReq>({});
  useEffect(() => {
    if (data)
      setForm({
        models_dir: data.config.models_dir,
        vram_policy: asVramPolicy(data.config.vram_policy),
        ram_budget: asRamBudget(data.config.ram_budget),
        spill_dir: data.config.spill_dir ?? "",
        text_encoder_mode: asTextEncoderMode(data.config.text_encoder_mode),
      });
  }, [data]);
  const save = useMutation({ mutationFn: () => settingsApi.save(form), onSuccess: () => qc.invalidateQueries({ queryKey: qk.status }) });
  const nav = useNavigate();
  return (
    <Card title="常用" extra={<button className="btn sm" onClick={() => nav("/setup")}>🧭 重新运行首次配置向导</button>}>
      <div style={{ display: "grid", gap: 12, maxWidth: 640 }}>
        <div className="field">
          <label>模型目录（可直接填 ComfyUI 的 models 目录）</label>
          <input value={form.models_dir ?? ""} onChange={(e) => setForm({ ...form, models_dir: e.target.value })} />
        </div>
        <div className="field">
          <label>显存策略</label>
          <select value={form.vram_policy ?? "auto"} onChange={(e) => setForm({ ...form, vram_policy: asVramPolicy(e.target.value) })}>
            <option value="auto">自动（按显存分档：4G→3gb、6G→4gb、8G→6gb 上限）</option>
            <option value="quality">画质优先</option>
            <option value="speed">速度优先</option>
            <option value="low_vram">低显存（再降一档，桌面占显存多时用）</option>
          </select>
        </div>
        <div className="field">
          <label>内存上限（--ram-budget）</label>
          <select value={form.ram_budget ?? "auto"} onChange={(e) => setForm({ ...form, ram_budget: asRamBudget(e.target.value) })}>
            <option value="auto">自动（tela 自己检测内存）</option>
            <option value="8gb">8 GB</option>
            <option value="12gb">12 GB</option>
            <option value="16gb">16 GB</option>
            <option value="24gb">24 GB</option>
          </select>
          <div className="hint">放不下的权重会写到溢出目录、出片时流式读取。16 GB 内存的电脑开着浏览器等软件时，可设 8–12 GB 防止卡死。需 tela ≥ 0.5.18。</div>
        </div>
        <div className="field">
          <label>溢出目录（--spill-dir，留空 = tela 默认）</label>
          <input value={form.spill_dir ?? ""} placeholder="例如 D:\tela-spill（建议放在 NVMe 固态盘）" onChange={(e) => setForm({ ...form, spill_dir: e.target.value })} />
        </div>
        <div className="field">
          <label>文本编码器</label>
          <select value={form.text_encoder_mode ?? "auto"} onChange={(e) => setForm({ ...form, text_encoder_mode: asTextEncoderMode(e.target.value) })}>
            <option value="auto">标准（Qwen3-VL 32B，INT4 优先）</option>
            <option value="plato_2b" disabled={!data?.models.plato_ready && form.text_encoder_mode !== "plato_2b"}>
              极省内存（Qwen3-VL 2B + Plato Key）{data?.models.plato_ready ? "" : " · 未下载"}
            </option>
          </select>
          <div className="hint">极省内存模式省磁盘和内存、提示词编码更快，但画面与 32B 不完全一致。需先在模型管家下载「Qwen3-VL 2B 文本编码器」和「Plato Key 2B」，tela ≥ 0.5.19。</div>
        </div>
        <div className="row">
          <button className="btn primary" onClick={() => save.mutate()} disabled={save.isPending}>保存</button>
          {save.isSuccess && <span className="chip ok">已保存</span>}
        </div>
        <ErrorBox error={save.error} />
      </div>
    </Card>
  );
}

function AiTab() {
  const { data } = useStatus();
  const qc = useQueryClient();
  const [f, setF] = useState({ llm_api_base: "", llm_api_key: "", llm_model: "", llm_auto_analyze: true });
  useEffect(() => {
    if (data) setF({ llm_api_base: data.config.llm_api_base, llm_api_key: data.config.llm_api_key, llm_model: data.config.llm_model, llm_auto_analyze: data.config.llm_auto_analyze });
  }, [data]);
  const test = useMutation({ mutationFn: () => llmApi.test(f) });
  const save = useMutation({ mutationFn: () => settingsApi.save(f), onSuccess: () => qc.invalidateQueries({ queryKey: qk.status }) });
  return (
    <Card title="AI 识别（任意 OpenAI 兼容接口：智谱 / DeepSeek / 通义 / OpenAI / Ollama…）">
      <div style={{ display: "grid", gap: 12, maxWidth: 640 }}>
        <div className="field"><label>接口地址</label><input value={f.llm_api_base} placeholder="https://api.deepseek.com/v1" onChange={(e) => setF({ ...f, llm_api_base: e.target.value })} /></div>
        <div className="field"><label>API Key</label><input type="password" value={f.llm_api_key} onChange={(e) => setF({ ...f, llm_api_key: e.target.value })} /></div>
        <div className="field"><label>模型名（看图识别需选视觉模型，如 qwen-vl-max / glm-4.5v）</label><input value={f.llm_model} onChange={(e) => setF({ ...f, llm_model: e.target.value })} /></div>
        <label className="row"><input type="checkbox" checked={f.llm_auto_analyze} onChange={(e) => setF({ ...f, llm_auto_analyze: e.target.checked })} /> 上传素材后自动识别</label>
        <div className="hint">开启后，参考图与视频截图会发送给你填写的服务商。</div>
        <div className="row">
          <button className="btn" onClick={() => test.mutate()} disabled={test.isPending}>{test.isPending ? "测试中…" : "测试连接"}</button>
          <button className="btn primary" onClick={() => save.mutate()}>保存</button>
          {test.isSuccess && <span className="chip ok">{test.data.message || "连接成功"}</span>}
          {save.isSuccess && <span className="chip ok">已保存</span>}
        </div>
        <ErrorBox error={test.error ?? save.error} />
      </div>
    </Card>
  );
}

const MCP_STATE: Record<string, { text: string; cls: string }> = {
  connected: { text: "连接中", cls: "ok" },
  idle: { text: "空闲中", cls: "ok" },
  disconnected: { text: "已断开", cls: "failed" },
  stopped: { text: "未启动", cls: "failed" },
};
const LOG_LINES = [100, 200, 500, 1000];
const ERR_RE = /error|exception|traceback|失败|错误/i;

function McpTab() {
  const qc = useQueryClient();
  const { data, refetch } = useMcpStatus();
  const { data: status } = useStatus();
  const restart = useMutation({ mutationFn: mcpApi.restart, onSettled: () => refetch() });
  const stop = useMutation({ mutationFn: mcpApi.stop, onSettled: () => refetch() });
  const autostart = useQuery({ queryKey: [...qk.mcp, "autostart"], queryFn: mcpApi.autostart });
  const setAutostart = useMutation({
    mutationFn: (on: boolean) => mcpApi.setAutostart(on),
    onSettled: () => void autostart.refetch(),
  });
  const withApp = useMutation({
    mutationFn: (on: boolean) => settingsApi.save({ mcp_with_app: on }),
    onSettled: () => void qc.invalidateQueries({ queryKey: qk.status }),
  });
  const openLog = useMutation({ mutationFn: mcpApi.openLog });

  const [lines, setLines] = useState(200);
  const [follow, setFollow] = useState(true);
  const [onlyErr, setOnlyErr] = useState(false);
  const log = useQuery({
    queryKey: [...qk.mcp, "log", lines],
    queryFn: () => mcpApi.log(lines),
    refetchInterval: follow ? 3000 : false,
  });
  const boxRef = useRef<HTMLPreElement>(null);
  const text = log.data?.text ?? "";
  const shown = onlyErr ? text.split("\n").filter((l) => ERR_RE.test(l)).join("\n") : text;
  useEffect(() => {
    if (follow && boxRef.current) boxRef.current.scrollTop = boxRef.current.scrollHeight;
  }, [shown, follow]);

  const st = MCP_STATE[data?.state ?? ""] ?? { text: data?.ok ? "运行中" : "未运行", cls: data?.ok ? "ok" : "failed" };
  const withAppOn = status?.config.mcp_with_app ?? true;
  const as = autostart.data;

  return (
    <div style={{ display: "grid", gap: 16 }}>
      <Card title="MCP 服务（Streamable HTTP）">
        <div style={{ display: "grid", gap: 10 }}>
          <div className="row">
            <span className={`chip ${st.cls}`}>{st.text}</span>
            <code>{data?.url}</code>
            <button className="btn sm" onClick={() => data && void navigator.clipboard.writeText(data.url)}>
              复制接入地址
            </button>
          </div>
          <div className="muted">
            工具数 {data?.tools ?? 0} · 最近调用 {data?.last_activity || "-"}
            {data?.pid && data.pid > 0 ? ` · PID ${data.pid}` : ""}
          </div>
          {data?.error && data.state !== "stopped" && <div className="muted" style={{ color: "var(--danger)" }}>{data.error}</div>}
          <div className="row">
            <button className="btn" disabled={restart.isPending} onClick={() => restart.mutate()}>
              {restart.isPending ? "重启中…" : data?.state === "stopped" ? "启动" : "重启"}
            </button>
            <button className="btn danger" disabled={stop.isPending || data?.state === "stopped"} onClick={() => stop.mutate()}>
              停止
            </button>
          </div>
          <ErrorBox error={restart.error ?? stop.error} />
        </div>
      </Card>

      <Card title="启动方式">
        <div style={{ display: "grid", gap: 12 }}>
          <label className="row" style={{ alignItems: "flex-start", gap: 10 }}>
            <input
              type="checkbox"
              checked={withAppOn}
              disabled={withApp.isPending}
              onChange={(e) => withApp.mutate(e.target.checked)}
            />
            <span>
              <b>随 TMH3 Studio 一起启动</b>（推荐）
              <div className="muted" style={{ fontSize: 12 }}>
                打开应用时顺带拉起桥接，关应用时一起退出；已经在运行（比如开机自启拉起的）就不重复启动。
                {data && data.with_app === false && withAppOn ? " 当前被环境变量 TMH3_MCP_AUTOSPAWN=0 关闭。" : ""}
              </div>
            </span>
          </label>
          <label className="row" style={{ alignItems: "flex-start", gap: 10 }}>
            <input
              type="checkbox"
              checked={!!as?.enabled}
              disabled={!as?.supported || setAutostart.isPending}
              onChange={(e) => setAutostart.mutate(e.target.checked)}
            />
            <span>
              <b>Windows 开机自启</b>
              <div className="muted" style={{ fontSize: 12 }}>
                {as?.supported === false
                  ? "只支持 Windows。"
                  : "登录 Windows 后在后台拉起桥接，不用打开应用，外部 AI 客户端随时能连；写在当前用户的启动项里，随时可关。"}
              </div>
            </span>
          </label>
          <ErrorBox error={withApp.error ?? setAutostart.error} />
        </div>
      </Card>

      <Card
        title="桥接日志"
        extra={
          <span className="muted" style={{ fontSize: 12 }}>
            {log.data?.exists ? `${(log.data.size / 1024).toFixed(1)} KB · 更新于 ${log.data.modified}` : "还没有日志"}
          </span>
        }
      >
        <div className="row" style={{ marginBottom: 10, flexWrap: "wrap", gap: 10 }}>
          <select value={lines} onChange={(e) => setLines(Number(e.target.value))} style={{ width: "auto" }}>
            {LOG_LINES.map((n) => (
              <option key={n} value={n}>
                最近 {n} 行
              </option>
            ))}
          </select>
          <label className="row" style={{ gap: 6 }}>
            <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
            自动刷新并滚到底
          </label>
          <label className="row" style={{ gap: 6 }}>
            <input type="checkbox" checked={onlyErr} onChange={(e) => setOnlyErr(e.target.checked)} />
            只看错误{log.data?.errors ? `（${log.data.errors}）` : ""}
          </label>
          <button className="btn sm" onClick={() => void log.refetch()}>刷新</button>
          <button className="btn sm" disabled={!text} onClick={() => void navigator.clipboard.writeText(shown)}>复制</button>
          <button className="btn sm" title={log.data?.path} onClick={() => openLog.mutate()}>打开所在文件夹</button>
        </div>
        <pre ref={boxRef} className="log-box" style={{ height: 320 }}>
          {shown
            ? shown.split("\n").map((l, i) => (
                <div key={i} className={ERR_RE.test(l) ? "log-err" : undefined}>
                  {l || "\u00a0"}
                </div>
              ))
            : onlyErr && text
              ? "这段日志里没有错误。"
              : "还没有日志。桥接启动后会写到这里。"}
        </pre>
        {openLog.data && !openLog.data.ok && (
          <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
            这台电脑不能直接打开文件夹，日志在：<code>{openLog.data.path}</code>
          </div>
        )}
      </Card>
    </div>
  );
}

function VersionTab() {
  const { data } = useVersions();
  return (
    <Card title="版本">
      <div className="kv">
        <dt>客户端</dt><dd>{data?.client}</dd>
        <dt>tela 主程序</dt><dd>{data?.tela || "未检测到"}</dd>
      </div>
      <div className="hint" style={{ marginTop: 12 }}>一键更新（Tauri updater）等签名密钥就绪后接入；目前请下载新版免安装包覆盖（模型与作品不受影响）。</div>
    </Card>
  );
}

export function SettingsPage() {
  const [tab, setTab] = useState<Tab>("常用");
  return (
    <>
      <h2 className="page-title">⚙️ 设置</h2>
      <div className="seg" style={{ marginBottom: 16 }}>
        {TABS.map((t) => (
          <button key={t} className={tab === t ? "active" : ""} onClick={() => setTab(t)}>{t}</button>
        ))}
      </div>
      {tab === "常用" && <GeneralTab />}
      {tab === "AI 识别" && <AiTab />}
      {tab === "方案库" && <WorkflowLibrary />}
      {tab === "MCP 配置" && <McpTab />}
      {tab === "版本" && <VersionTab />}
    </>
  );
}
