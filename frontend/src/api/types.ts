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

// ---- 响应：同样取自后端 OpenAPI（tmh3_studio/responses.py，extra="allow"，未声明字段为 unknown）----
export type GenResult = S["GenResult"];
export type TaskState = S["TaskState"];
export type DriverInfo = S["DriverInfo"];
export type StudioConfig = S["StudioConfig"];
export type ModelEntry = S["ModelEntry"];
export type StatusResponse = S["StatusResponse"];
export type PerformanceResponse = S["PerformanceResponse"];
export type LibraryItem = S["LibraryItem"];
export type LibraryPage = S["LibraryPage"];
export type GalleryResponse = S["GalleryResponse"];
/** 前端约定的任务状态取值（后端字段是 string） */
export type JobStatus = "waiting" | "queued" | "running" | "done" | "failed" | "cancelled";
export type BatchItem = S["BatchItem"];
export type BatchState = S["BatchState"];
export type BatchSummary = S["BatchSummary"];
export type BatchListResponse = S["BatchListResponse"];
export type WorkflowPreset = S["WorkflowPreset"];
export type WorkflowsResponse = S["WorkflowsResponse"];
export type HardwareReport = S["HardwareReport"];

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
  /** 「随 TMH3 Studio 一起启动」实际是否生效（环境变量可强制关） */
  with_app?: boolean;
}

/** GET /api/mcp/log */
export type McpLog = S["McpLogResponse"];
/** GET /api/mcp/autostart */
export type McpAutostart = S["McpAutostartResponse"];

/** GET /api/engine/version */
export type EngineCapabilities = S["EngineCapabilities"];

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
