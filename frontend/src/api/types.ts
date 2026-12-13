/**
 * 请求类型直接取自后端 OpenAPI（npm run gen:api 重新生成），与 Pydantic 模型保持一致。
 * 响应类型目前手写（旧接口返回 dict），Phase 1b 会在后端补 response_model 后同样改为生成。
 */
import type { components } from "./openapi";

type S = components["schemas"];
// 请求体：带默认值的字段在前端可省略
type Loose<T> = Partial<T>;
export type ImageGenReq = Loose<S["ImageGenReq"]> & { prompt: string };
export type VideoGenReq = Loose<S["VideoGenReq"]> & { prompt: string };
export type SwapGenReq = Loose<S["SwapGenReq"]> & Pick<S["SwapGenReq"], "role_image" | "guide_video" | "role_desc">;
export type SwapPromptPreviewReq = Loose<S["SwapPromptPreviewReq"]>;
export type SwapEngine = "ref2va" | "viggle";
export type SettingsReq = S["SettingsReq"];
export type LoraSpec = S["LoraSpec"];

export type MediaKind = "image" | "video" | "swap";

export interface GenResult {
  kind: MediaKind;
  url: string;
  name: string;
  size?: string;
  gen_seconds?: number;
  start_time_str?: string;
  model?: string;
  ratio?: string;
  prompt?: string;
  seed?: string | number;
  steps?: string | number;
  lora?: string;
  duration?: number;
  /** 换人：同一片段、同帧率的原视频，用于左右对比 */
  orig_url?: string;
  /** 换人：ref2va | viggle */
  engine?: string;
}

export interface TaskState {
  running: boolean;
  task_type: string;
  title: string;
  progress_text: string;
  last_error: string;
  last_result: GenResult | null;
}

export interface DriverInfo {
  has_gpu: boolean;
  gpu_name: string;
  driver_version: string;
  vram_total_gb: number;
  driver_ok: boolean;
  message: string;
}

export interface StudioConfig {
  onboarding_done: boolean;
  user_mode: string;
  models_dir: string;
  vram_policy: "auto" | "quality" | "speed" | "low_vram" | string;
  llm_api_base: string;
  llm_api_key: string;
  llm_model: string;
  llm_auto_analyze: boolean;
}

export interface ModelEntry {
  filename: string;
  role?: string;
  size_gb?: number;
  [k: string]: unknown;
}

export interface StatusResponse {
  config: StudioConfig;
  llm_enabled: boolean;
  env: {
    root_dir: string;
    ram_total_gb: number;
    tela_exe_ok: boolean;
    cublas_ok: boolean;
    cuda_missing_dlls: string[];
    driver: DriverInfo;
    ffmpeg_ok: boolean;
    ffmpeg_path: string;
    doctor: { gpu_name: string; vram_total_gb: number; vram_free_gb: number; vram_tier: string };
  };
  models: {
    models_dir: string;
    exists: boolean;
    available_dit?: ModelEntry[];
    available_loras?: ModelEntry[];
    /** 已装齐（DiT + Flash VAE）的 RelayVSR 档位 */
    available_upscales?: ("x2" | "x4")[];
    /** Viggle Remake 换人主模型（不在 available_dit 里） */
    available_viggle?: { filename: string; size_gb: number; precision: string }[];
    ready_for_swap?: boolean;
    ready_for_viggle?: boolean;
    [k: string]: unknown;
  };
  [k: string]: unknown;
}

export interface PerformanceResponse {
  cpu: { percent: number };
  memory: { used_gb: number; total_gb: number; percent: number };
  vram: { used_gb: number; total_gb: number; percent: number; gpu_name: string; has_gpu: boolean };
  time: string;
  cached: boolean;
}

export interface LibraryItem {
  kind: MediaKind;
  name: string;
  url: string;
  thumb_url: string;
  mtime: number;
  time_str: string;
  date_key: string;
  duration?: number;
}

export interface LibraryPage {
  items: LibraryItem[];
  total: number;
  offset: number;
  limit: number;
}

export type JobStatus = "queued" | "running" | "done" | "failed" | "cancelled";

export interface BatchItem {
  id: string;
  index: number;
  label: string;
  workflow: string;
  status: JobStatus;
  error: string;
  elapsed?: number;
  result: GenResult | null;
  result_exists: boolean;
  params: Record<string, unknown>;
  retry_of: string;
  progress: number;
  progress_stage: string;
  source: "local" | "mcp";
  kind: MediaKind;
}

export interface BatchState {
  batch_id: string;
  status: string;
  total: number;
  items: BatchItem[];
  created_at: string;
  finished_at: string;
  on_error: string;
}

export interface BatchSummary {
  batch_id: string;
  status: string;
  total: number;
  done: number;
  failed: number;
  cancelled: number;
  created_at: string;
  finished_at: string;
  is_current: boolean;
}

export interface BatchListResponse {
  batches: BatchSummary[];
  total: number;
  page: number;
  page_size: number;
  has_more: boolean;
}

export interface WorkflowPreset {
  label: string;
  kind: "image" | "video" | string;
  checkpoint: string;
  loras: LoraSpec[];
  defaults: Record<string, unknown>;
  engine: Record<string, unknown>;
}

export interface WorkflowsResponse {
  version: number;
  workflows: Record<string, WorkflowPreset>;
}

export interface UploadResponse {
  ok: boolean;
  path: string;
  url: string;
  filename: string;
  orig_name: string;
  media_type: "image" | "video" | "audio";
  meta: Record<string, unknown>;
}

export interface McpStatus {
  ok: boolean;
  state: string;
  url: string;
  health_url: string;
  pid: number | null;
  tools: number;
  last_activity: string;
  active: boolean;
  error?: string;
  log_file: string;
  log_tail: string;
}

/** GET /api/engine/version */
export interface EngineCapabilities {
  ok: boolean;
  source: "cli" | "version_file" | "unknown";
  version: string;
  abi: number | null;
  multi_ref_video: boolean;
  max_ref_videos: number;
  max_ref_images: number;
  per_video_megapixels: boolean;
  codec_motion_fix: boolean;
  codec_ref_lora_required: boolean;
  spark: boolean;
  /** TMH3-Studio 推荐的 tela 版本（当前 0.5.20） */
  recommended: string;
  upgrade_recommended: boolean;
  /** tela ≥ 0.5.6：NVIDIA AnyFlow 2.0 四步加速 */
  anyflow2: boolean;
  /** 0.5.9 ≤ v < 0.5.18：32GB 内存主机每次出片多等 20–30 秒加载 */
  text_spill_regression: boolean;
  /** 0.5.16 / 0.5.17：INT4 主模型 :branch LoRA 可能崩溃 */
  branch_lora_crash: boolean;
  /** tela ≥ 0.5.19：RelayVSR 2× 超分 */
  upscaler: boolean;
  /** tela ≥ 0.5.20：RelayVSR 4× 超分 */
  upscaler_x4: boolean;
  /** < 0.5.20：中文 Windows 可能报 Win32 1113 */
  win_acp_1113: boolean;
  notes: string[];
}

export interface LocalVersions {
  client: string;
  tela: string;
  tela_recommended?: string;
}

/** /api/logs/stream 的 SSE 事件 */
export type LogEvent =
  | { line: string; ansi?: string }
  | { hud_lines: string[] }
  | { hud_status: string }
  | { clear_hud: true };
