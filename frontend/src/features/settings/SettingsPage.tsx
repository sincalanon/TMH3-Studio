/**
 * 设置中心（Phase 2 先迁移：常用 / AI 识别 / MCP 状态 / 版本）。
 * 模型路径向导、方案库编辑、一键更新在 Phase 4 迁移，过渡期可在旧版界面操作。
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { llmApi, mcpApi, settingsApi } from "@/api/endpoints";
import type { SettingsReq } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { qk, useMcpStatus, useStatus, useVersions } from "@/hooks/queries";

const TABS = ["常用", "AI 识别", "MCP 配置", "版本"] as const;
type Tab = (typeof TABS)[number];

type VramPolicy = NonNullable<SettingsReq["vram_policy"]>;
const VRAM_POLICIES: readonly VramPolicy[] = ["auto", "quality", "speed", "low_vram"];
/** 配置文件里的值是自由字符串（旧版可能写过别的），不认识的按「自动」处理 */
const asVramPolicy = (v: string | null | undefined): VramPolicy =>
  VRAM_POLICIES.includes(v as VramPolicy) ? (v as VramPolicy) : "auto";

function GeneralTab() {
  const { data } = useStatus();
  const qc = useQueryClient();
  const [form, setForm] = useState<SettingsReq>({});
  useEffect(() => {
    if (data) setForm({ models_dir: data.config.models_dir, vram_policy: asVramPolicy(data.config.vram_policy) });
  }, [data]);
  const save = useMutation({ mutationFn: () => settingsApi.save(form), onSuccess: () => qc.invalidateQueries({ queryKey: qk.status }) });
  return (
    <Card title="常用">
      <div style={{ display: "grid", gap: 12, maxWidth: 640 }}>
        <div className="field">
          <label>模型目录（可直接填 ComfyUI 的 models 目录）</label>
          <input value={form.models_dir ?? ""} onChange={(e) => setForm({ ...form, models_dir: e.target.value })} />
        </div>
        <div className="field">
          <label>显存策略</label>
          <select value={form.vram_policy ?? "auto"} onChange={(e) => setForm({ ...form, vram_policy: asVramPolicy(e.target.value) })}>
            <option value="auto">自动（按显存匹配）</option>
            <option value="quality">画质优先</option>
            <option value="speed">速度优先</option>
            <option value="low_vram">低显存</option>
          </select>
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

function McpTab() {
  const { data, refetch } = useMcpStatus();
  const restart = useMutation({ mutationFn: mcpApi.restart, onSettled: () => refetch() });
  const stop = useMutation({ mutationFn: mcpApi.stop, onSettled: () => refetch() });
  return (
    <Card title="MCP 服务（Streamable HTTP）">
      <div style={{ display: "grid", gap: 10 }}>
        <div className="row">
          <span className={`chip ${data?.ok ? "ok" : "failed"}`}>{data?.ok ? "运行中" : "未运行"}</span>
          <code>{data?.url}</code>
          <button className="btn sm" onClick={() => data && void navigator.clipboard.writeText(data.url)}>复制接入地址</button>
        </div>
        <div className="muted">工具数 {data?.tools ?? 0} · 最近活动 {data?.last_activity || "-"}</div>
        <div className="row">
          <button className="btn" onClick={() => restart.mutate()}>重启</button>
          <button className="btn danger" onClick={() => stop.mutate()}>停止</button>
        </div>
        {data?.log_tail && <pre className="log-box">{data.log_tail}</pre>}
      </div>
    </Card>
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
      <div className="hint" style={{ marginTop: 12 }}>检查更新 / 一键更新在 Phase 5 随新桌面壳一起迁移（Tauri updater）。</div>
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
      {tab === "MCP 配置" && <McpTab />}
      {tab === "版本" && <VersionTab />}
    </>
  );
}
