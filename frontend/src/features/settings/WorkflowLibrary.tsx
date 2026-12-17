/**
 * 设置 → 方案库（迁移自旧版 v1.2.0 #set-page-workflows）。
 * 四类业务分组（生图 / 文生·首帧图 / 多参组合 / 首尾帧），每组可新建、编辑、复制 MCP 调用、删除。
 * 编辑即自动保存（停手 0.8 秒后写 workflows.json）：已有方案直接覆盖；新方案在 MCP 调用名合法且不重名后第一次保存，
 * 之后调用名锁定（它就是 tela_workflow_run 的 name）。生图页 / 视频页的「方案」下拉和 MCP 立即能用。
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { workflowApi } from "@/api/endpoints";
import type { WorkflowPreset } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { qk, useStatus, useWorkflows } from "@/hooks/queries";
import {
  BIZ_TYPES,
  type BizType,
  LORA_MODES,
  type LoraRow,
  type WfForm,
  bizTypeOf,
  emptyForm,
  fromForm,
  mcpCallSnippet,
  mcpNameProblem,
  toForm,
} from "./workflowForm";

const AUTOSAVE_MS = 800;

const SIZES = [
  ["auto", "自动"],
  ["1280x704", "16:9（1280×704）"],
  ["1920x1088", "高清（1920×1088）"],
  ["736x1312", "9:16（736×1312）"],
  ["1024x1024", "1:1（1024×1024）"],
];
const MPS = [
  ["auto", "自动"],
  ["4mp", "4MP · 2K"],
  ["8mp", "8MP · 4K"],
  ["16mp", "16MP · 5K"],
];

function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <div className="field">
      <label>{label}</label>
      {children}
      {hint && <div className="muted" style={{ fontSize: 11.5, marginTop: 3 }}>{hint}</div>}
    </div>
  );
}

function Select({ value, options, onChange }: { value: string; options: string[][]; onChange: (v: string) => void }) {
  const has = options.some(([v]) => v === value);
  return (
    <select value={value} onChange={(e) => onChange(e.target.value)}>
      {!has && <option value={value}>{value}</option>}
      {options.map(([v, l]) => (
        <option key={v} value={v}>
          {l}
        </option>
      ))}
    </select>
  );
}

type SaveState = { kind: "idle" | "waiting" | "saving" | "saved" | "error"; text: string };

function Editor({
  initial,
  isNew: isNewInit,
  base,
  taken,
  onClose,
  onBizChange,
}: {
  initial: WfForm;
  isNew: boolean;
  base?: WorkflowPreset;
  taken: string[];
  onClose: () => void;
  onBizChange?: (b: BizType) => void;
}) {
  const qc = useQueryClient();
  const { data: status } = useStatus();
  const [f, setF] = useState<WfForm>(initial);
  const [isNew, setIsNew] = useState(isNewInit);
  const [st, setSt] = useState<SaveState>({ kind: "idle", text: isNewInit ? "新方案：填好 MCP 调用名后自动保存。" : "改动会自动保存。" });
  const dirty = useRef(false);
  const baseRef = useRef<WorkflowPreset | undefined>(base);

  const dits = (status?.models?.available_dit ?? []).map((m) => m.filename);
  const loraFiles = (status?.models?.available_loras ?? []).map((m) => m.filename);

  const save = useMutation({
    mutationFn: (form: WfForm) => {
      const cfg = fromForm(form, baseRef.current);
      return workflowApi.save(form.name.trim(), cfg).then(() => cfg);
    },
    onMutate: () => setSt({ kind: "saving", text: "保存中…" }),
    onSuccess: (cfg) => {
      baseRef.current = cfg;
      setIsNew(false);
      setSt({ kind: "saved", text: `已自动保存 ✓ ${new Date().toLocaleTimeString("zh-CN", { hour12: false })}` });
      void qc.invalidateQueries({ queryKey: qk.workflows });
    },
    onError: (e) => setSt({ kind: "error", text: `保存失败：${e instanceof Error ? e.message : String(e)}` }),
  });

  const nameProblem = mcpNameProblem(f.name);
  const nameTaken = isNew && taken.includes(f.name.trim());

  useEffect(() => {
    if (!dirty.current) return;
    if (isNew && (nameProblem || nameTaken)) {
      setSt({ kind: "waiting", text: nameTaken ? "这个 MCP 调用名已被别的方案占用，换一个。" : "填好合法的 MCP 调用名后自动保存。" });
      return;
    }
    setSt({ kind: "waiting", text: "等你停手后保存…" });
    const t = setTimeout(() => save.mutate(f), AUTOSAVE_MS);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [f]);

  const set = (patch: Partial<WfForm>) => {
    dirty.current = true;
    setF((cur) => ({ ...cur, ...patch }));
  };
  const setLora = (i: number, patch: Partial<LoraRow>) => set({ loras: f.loras.map((l, j) => (j === i ? { ...l, ...patch } : l)) });

  const color = st.kind === "error" ? "var(--danger)" : st.kind === "saved" ? "var(--ok)" : "var(--text-dim)";

  return (
    <div className="wf-editor">
      <div className="row" style={{ justifyContent: "space-between", marginBottom: 10 }}>
        <b>{isNewInit ? "＋ 新建方案" : `✎ 编辑方案 · ${initial.label || initial.name}`}</b>
        <span style={{ fontSize: 12, color }}>{st.text}</span>
      </div>
      <div className="grid-2">
        <Field label="方案名称（可以用中文）">
          <input value={f.label} placeholder="如 Pika 2 步极速" onChange={(e) => set({ label: e.target.value })} />
        </Field>
        <Field
          label="MCP 调用名"
          hint={isNew ? (f.name ? nameProblem || (nameTaken ? "已被占用" : "✓ 可用") : "必填，英文 / 数字 / 下划线 / 短横线") : "已保存的方案不能改调用名"}
        >
          <input
            value={f.name}
            disabled={!isNew}
            placeholder="如 pika-2step"
            style={isNew && f.name && (nameProblem || nameTaken) ? { borderColor: "var(--danger)" } : undefined}
            onChange={(e) => set({ name: e.target.value })}
          />
        </Field>
        <Field label="业务类型">
          <Select value={f.biz} options={BIZ_TYPES.map((t) => [t.key, `${t.ico} ${t.label}`])} onChange={(v) => {
              set({ biz: v as BizType });
              onBizChange?.(v as BizType);
            }} />
        </Field>
        <Field label="主模型">
          <Select value={f.checkpoint} options={[["auto", "自动（按素材匹配）"], ...dits.map((d) => [d, d])]} onChange={(v) => set({ checkpoint: v })} />
        </Field>
        <Field label="画幅">
          <Select value={f.size} options={SIZES} onChange={(v) => set({ size: v })} />
        </Field>
        <Field label="分辨率">
          <Select value={f.mp} options={MPS} onChange={(v) => set({ mp: v })} />
        </Field>
        {f.biz !== "image" && (
          <Field label="时长（秒，auto = 用页面上的）">
            <input list="wf-seconds" value={f.seconds} onChange={(e) => set({ seconds: e.target.value })} />
            <datalist id="wf-seconds">
              {["auto", "3", "5", "8", "10"].map((s) => (
                <option key={s} value={s} />
              ))}
            </datalist>
          </Field>
        )}
        <Field label="步数（auto = 自动）">
          <input list="wf-steps" value={f.steps} onChange={(e) => set({ steps: e.target.value })} />
          <datalist id="wf-steps">
            {["auto", "4", "6", "8", "12", "20", "25"].map((s) => (
              <option key={s} value={s} />
            ))}
          </datalist>
        </Field>
      </div>

      <div style={{ margin: "12px 0" }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <b style={{ fontSize: 13 }}>LoRA</b>
          <button className="btn sm" onClick={() => set({ loras: [...f.loras, { path: "", weight: 1, mode: "fold" }] })}>
            ＋ 添加 LoRA
          </button>
        </div>
        {f.loras.length === 0 && <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>不用 LoRA。</div>}
        {f.loras.map((l, i) => (
          <div key={i} className="row" style={{ gap: 8, marginTop: 8, flexWrap: "wrap" }}>
            <select value={l.path} style={{ flex: "1 1 260px" }} onChange={(e) => setLora(i, { path: e.target.value })}>
              <option value="">— 选择 LoRA 文件 —</option>
              {!loraFiles.includes(l.path) && l.path && <option value={l.path}>{l.path}</option>}
              {loraFiles.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
            <input type="number" step={0.1} value={l.weight} style={{ width: 80 }} title="强度" onChange={(e) => setLora(i, { weight: Number(e.target.value) })} />
            <select value={l.mode} style={{ width: "auto" }} onChange={(e) => setLora(i, { mode: e.target.value as LoraRow["mode"] })}>
              {Object.entries(LORA_MODES).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
            <button className="btn sm" onClick={() => set({ loras: f.loras.filter((_, j) => j !== i) })}>
              移除
            </button>
          </div>
        ))}
      </div>

      <details className="adv">
        <summary>⚙️ 引擎参数（都留「自动」最稳）</summary>
        <div className="grid-2" style={{ marginTop: 10 }}>
          <Field label="采样器">
            <Select value={f.sampler} options={[["auto", "自动"], ["lcm", "lcm"], ["euler", "euler"]]} onChange={(v) => set({ sampler: v })} />
          </Field>
          <Field label="图像 VAE">
            <Select
              value={f.imageVae}
              options={[["auto", "自动"], ["ostris_h3_image_vae_fp16.safetensors", "ostris_h3_image_vae_fp16.safetensors"]]}
              onChange={(v) => set({ imageVae: v })}
            />
          </Field>
          <Field label="DIT 量化" hint="8G 以内显卡建议 int4 或自动">
            <Select value={f.quantDit} options={[["auto", "自动"], ["int4", "int4"], ["int8", "int8"]]} onChange={(v) => set({ quantDit: v })} />
          </Field>
          <Field label="VAE 解码量化" hint="低显存手动选 fp16 可能爆显存">
            <Select value={f.quantVae} options={[["auto", "自动"], ["int8", "int8"], ["fp16", "高精度 fp16"]]} onChange={(v) => set({ quantVae: v })} />
          </Field>
          <Field label="CFG">
            <input value={f.cfg} onChange={(e) => set({ cfg: e.target.value })} />
          </Field>
          <Field label="Shift">
            <input value={f.shift} onChange={(e) => set({ shift: e.target.value })} />
          </Field>
        </div>
      </details>

      <div className="row" style={{ marginTop: 12, gap: 8 }}>
        <button className="btn" onClick={onClose}>
          {st.kind === "saving" || st.kind === "waiting" ? "收起（会继续保存）" : "完成"}
        </button>
        {!isNew && (
          <button className="btn sm" onClick={() => void navigator.clipboard.writeText(mcpCallSnippet(f.name.trim()))}>
            复制 MCP 调用代码
          </button>
        )}
      </div>
      <ErrorBox error={save.error} />
    </div>
  );
}

function summary(w: WorkflowPreset): string {
  const d = (w.defaults ?? {}) as Record<string, unknown>;
  const e = (w.engine ?? {}) as Record<string, unknown>;
  const loras = (w.loras ?? []).map((l) => (typeof l === "string" ? l : String((l as Record<string, unknown>).path ?? ""))).filter(Boolean);
  const parts = [
    w.checkpoint || "auto",
    loras.length ? loras.join(" · ") : "无 LoRA",
    `画幅 ${d.size ?? "自动"}`,
    `分辨率 ${d.mp ?? "自动"}`,
  ];
  if ((w.kind || "video") !== "image") parts.push(`时长 ${d.seconds ?? "自动"}`);
  parts.push(`步数 ${d.steps ?? "自动"}`, `采样 ${e.sampler ?? "自动"}`);
  return parts.join(" · ");
}

export function WorkflowLibrary() {
  const qc = useQueryClient();
  const { data, refetch, isFetching } = useWorkflows();
  const [active, setActive] = useState<BizType>("multiref");
  const [editing, setEditing] = useState<{ key: string; name: string | null; biz: BizType } | null>(null);
  const del = useMutation({
    mutationFn: (name: string) => workflowApi.remove(name),
    onSuccess: () => void qc.invalidateQueries({ queryKey: qk.workflows }),
  });

  const wfs = useMemo(() => (data?.workflows ?? {}) as Record<string, WorkflowPreset>, [data]);
  const grouped = useMemo(() => {
    const g: Record<BizType, string[]> = { image: [], standard: [], multiref: [], fl2va: [] };
    for (const n of Object.keys(wfs)) g[bizTypeOf(wfs[n])].push(n);
    return g;
  }, [wfs]);
  const list = grouped[active];

  const openNew = () => setEditing({ key: `new-${Date.now()}`, name: null, biz: active });
  const openEdit = (n: string) => setEditing({ key: `edit-${n}-${Date.now()}`, name: n, biz: bizTypeOf(wfs[n]) });

  return (
    <Card
      title="方案库"
      extra={
        <button className="btn sm" disabled={isFetching} onClick={() => void refetch()}>
          ↻ 重新加载
        </button>
      }
    >
      <div className="hint" style={{ marginBottom: 12 }}>
        方案 = 一套固定的模型、LoRA 和参数。存好后生图 / 视频页的「方案」下拉能选，外部 AI 也能用 MCP 按名字调用。编辑时自动保存。
      </div>
      <div className="row" style={{ flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
        {BIZ_TYPES.map((t) => (
          <button key={t.key} className={`pill ${active === t.key ? "active" : ""}`} onClick={() => setActive(t.key)}>
            {t.ico} {t.label} <span className="pill-count">{grouped[t.key].length}</span>
          </button>
        ))}
        <button className="btn sm primary" style={{ marginLeft: "auto" }} onClick={openNew}>
          ＋ 新建
        </button>
      </div>

      {editing && editing.name === null && (
        <Editor
          key={editing.key}
          initial={emptyForm(editing.biz)}
          isNew
          taken={Object.keys(wfs)}
          onClose={() => setEditing(null)}
          onBizChange={setActive}
        />
      )}

      {list.length === 0 && !(editing && editing.name === null) && <div className="muted">这一类还没有方案，点「＋ 新建」。</div>}
      <div style={{ display: "grid", gap: 10 }}>
        {list.map((n) => {
          const w = wfs[n]!;
          const isEditing = editing?.name === n;
          return (
            <div key={n} className={`wf-item ${isEditing ? "editing" : ""}`}>
              <div className="row" style={{ gap: 8 }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <b>{w.label || n}</b> <code className="muted" style={{ fontSize: 11.5 }}>{n}</code>
                  <div className="muted" style={{ fontSize: 12, marginTop: 2, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {summary(w)}
                  </div>
                </div>
                {!isEditing && (
                  <button className="btn sm" onClick={() => openEdit(n)}>
                    编辑
                  </button>
                )}
                <button className="btn sm" title={mcpCallSnippet(n)} onClick={() => void navigator.clipboard.writeText(mcpCallSnippet(n))}>
                  复制调用
                </button>
                <button
                  className="btn sm danger"
                  disabled={del.isPending}
                  onClick={() => {
                    if (window.confirm(`删除方案「${w.label || n}」？外部 AI 也将不能再按这个名字调用。`)) {
                      if (isEditing) setEditing(null);
                      del.mutate(n);
                    }
                  }}
                >
                  删除
                </button>
              </div>
              {isEditing && (
                <div style={{ marginTop: 10 }}>
                  <Editor
                    key={editing.key}
                    initial={toForm(n, w)}
                    isNew={false}
                    base={w}
                    taken={Object.keys(wfs)}
                    onClose={() => setEditing(null)}
                    onBizChange={setActive}
                  />
                </div>
              )}
            </div>
          );
        })}
      </div>
      <ErrorBox error={del.error} />
    </Card>
  );
}
