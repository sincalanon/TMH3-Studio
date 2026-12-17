/**
 * 方案库：workflows.json 条目 ⇄ 编辑表单。
 * 四种业务类型（与旧版 v1.2.0 WF_TYPES 一致）：生图 = kind image；视频按 defaults.video_submode 细分，kind 仍是 video，
 * 这样生成链路和 MCP（tela_workflow_run）不用改。旧的 swap 方案归到「文生 / 首帧图」，不丢数据。
 * 表单只改认识的字段，其余字段（defaults.aspect、engine.vram_budget 等）原样保留。
 */
import type { WorkflowPreset } from "@/api/types";

export type BizType = "image" | "standard" | "multiref" | "fl2va";

export const BIZ_TYPES: { key: BizType; label: string; ico: string; kind: "image" | "video"; sub: string | null }[] = [
  { key: "image", label: "生图", ico: "🎨", kind: "image", sub: null },
  { key: "standard", label: "文生 / 首帧图", ico: "✨", kind: "video", sub: "standard" },
  { key: "multiref", label: "多参组合 (Ref2VA)", ico: "🧩", kind: "video", sub: "multiref" },
  { key: "fl2va", label: "首尾帧 (FL2VA)", ico: "🎞️", kind: "video", sub: "fl2va" },
];

export const MCP_NAME_RE = /^[A-Za-z0-9_-]{1,64}$/;

export function bizTypeOf(w: WorkflowPreset | undefined): BizType {
  if (!w) return "standard";
  const k = (w.kind || "video").toLowerCase();
  if (k === "image") return "image";
  if (k === "swap") return "standard";
  const sub = String((w.defaults as Record<string, unknown> | null | undefined)?.video_submode ?? "standard");
  return (BIZ_TYPES.some((t) => t.key === sub) ? sub : "standard") as BizType;
}

export interface LoraRow {
  path: string;
  weight: number;
  mode: "fold" | "branch" | "ref";
}

export interface WfForm {
  biz: BizType;
  label: string;
  name: string;
  checkpoint: string;
  loras: LoraRow[];
  size: string;
  mp: string;
  seconds: string;
  steps: string;
  sampler: string;
  imageVae: string;
  quantDit: string;
  quantVae: string;
  cfg: string;
  shift: string;
}

export const LORA_MODES: Record<LoraRow["mode"], string> = { fold: "默认叠加", branch: "分支增强", ref: "参考控制" };

const str = (v: unknown, dflt: string) => (v === undefined || v === null || v === "" ? dflt : String(v));

export function emptyForm(biz: BizType): WfForm {
  return {
    biz,
    label: "",
    name: "",
    checkpoint: "auto",
    loras: [],
    size: "auto",
    mp: "auto",
    seconds: "5",
    steps: "auto",
    sampler: "auto",
    imageVae: "auto",
    quantDit: "auto",
    quantVae: "auto",
    cfg: "auto",
    shift: "auto",
  };
}

export function toForm(name: string, w: WorkflowPreset): WfForm {
  const d = (w.defaults ?? {}) as Record<string, unknown>;
  const e = (w.engine ?? {}) as Record<string, unknown>;
  const loras = (w.loras ?? []).map((l) =>
    typeof l === "string"
      ? { path: l, weight: 1, mode: "fold" as const }
      : {
          path: String((l as Record<string, unknown>).path ?? ""),
          weight: Number((l as Record<string, unknown>).weight ?? 1) || 1,
          mode: (["fold", "branch", "ref"].includes(String((l as Record<string, unknown>).mode))
            ? (l as Record<string, unknown>).mode
            : "fold") as LoraRow["mode"],
        },
  );
  return {
    biz: bizTypeOf(w),
    label: w.label || name,
    name,
    checkpoint: w.checkpoint || "auto",
    loras,
    size: str(d.size, "auto"),
    mp: str(d.mp, "auto"),
    seconds: str(d.seconds, "auto"), // 旧方案没写时长 = 用页面上的时长，不能凭空补 5 秒
    steps: str(d.steps, "auto"),
    sampler: str(e.sampler, "auto"),
    imageVae: e.quant_vae_dec ? "auto" : str(e.image_vae, "auto"),
    quantDit: str(e.quant_dit, "auto"),
    quantVae: str(e.quant_vae_dec, "auto"),
    cfg: str(e.cfg, "auto"),
    shift: str(e.shift, "auto"),
  };
}

const isAuto = (v: string) => !v.trim() || v === "auto" || v === "自动";
const numOr = (v: string): number | string => (Number.isFinite(Number(v)) && v.trim() !== "" ? Number(v) : v.trim());

/** 表单 → workflows.json 条目；base 是原条目，未知字段保留 */
export function fromForm(f: WfForm, base?: WorkflowPreset): WorkflowPreset {
  const t = BIZ_TYPES.find((x) => x.key === f.biz) ?? BIZ_TYPES[2]!;
  const defaults: Record<string, unknown> = { ...((base?.defaults ?? {}) as Record<string, unknown>) };
  const engine: Record<string, unknown> = { ...((base?.engine ?? {}) as Record<string, unknown>) };
  const put = (o: Record<string, unknown>, k: string, v: string, asNum = false) => {
    if (isAuto(v)) delete o[k];
    else o[k] = asNum ? numOr(v) : v.trim();
  };
  put(defaults, "size", f.size);
  put(defaults, "mp", f.mp);
  if (f.biz === "image") delete defaults.seconds;
  else put(defaults, "seconds", f.seconds, true);
  put(defaults, "steps", f.steps, true);
  if (t.sub) defaults.video_submode = t.sub;
  else delete defaults.video_submode;
  put(engine, "sampler", f.sampler);
  put(engine, "image_vae", f.imageVae);
  put(engine, "quant_dit", f.quantDit);
  put(engine, "quant_vae_dec", f.quantVae);
  put(engine, "cfg", f.cfg, true);
  put(engine, "shift", f.shift, true);
  return {
    ...(base ?? {}),
    label: f.label.trim() || f.name.trim(),
    kind: t.kind,
    checkpoint: f.checkpoint.trim() || "auto",
    loras: f.loras.filter((l) => l.path.trim()).map((l) => ({ path: l.path.trim(), weight: Number.isFinite(l.weight) ? l.weight : 1, mode: l.mode })),
    defaults,
    engine,
  };
}

export function mcpNameProblem(name: string): string {
  if (!name.trim()) return "必填：MCP 调用名只能用英文字母、数字、下划线、短横线，例如 pika-2step";
  if (!MCP_NAME_RE.test(name.trim())) return "不合法：不能有中文或空格，只能用英文字母、数字、下划线、短横线";
  return "";
}

export function mcpCallSnippet(name: string): string {
  return `tela_workflow_run(name="${name}", prompt="你的画面描述", refs=["参考素材绝对路径"])`;
}
