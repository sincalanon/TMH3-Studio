/** 按业务模块组织的 API 函数。路径与旧版 /api/* 完全一致，MCP 桥接共用同一套接口。 */
import { get, post, request } from "./client";
import type {
  BatchListResponse,
  BatchState,
  EngineCapabilities,
  HardwareReport,
  ImageGenReq,
  LibraryPage,
  LocalVersions,
  McpAutostart,
  McpLog,
  McpStatus,
  PerformanceResponse,
  SettingsReq,
  StatusResponse,
  SwapGenReq,
  SwapPromptPreviewReq,
  TaskState,
  UploadResponse,
  VideoGenReq,
  WorkflowPreset,
  WorkflowsResponse,
} from "./types";

type Ok = { ok: boolean; message?: string };

export const systemApi = {
  status: () => get<StatusResponse>("/api/status"),
  performance: () => get<PerformanceResponse>("/api/performance"),
  cleanCache: () => post<Ok>("/api/cache/clean"),
  unloadModels: () => post<Ok>("/api/models/unload"),
  logsFull: () => get<{ lines: string[] }>("/api/logs/full"),
  openFolder: () => post<Ok>("/api/open-folder"),
};

export const engineApi = {
  /** 本机 tela 版本 / ABI / 按版本区分的能力（多段参考视频上限等） */
  version: (refresh = false) => get<EngineCapabilities>("/api/engine/version", refresh ? { refresh: true } : {}),
};

export const taskApi = {
  state: () => get<TaskState>("/api/task"),
  cancel: () => post<Ok>("/api/task/cancel"),
  generateImage: (req: ImageGenReq) => post<Ok>("/api/generate/image", req),
  generateVideo: (req: VideoGenReq) => post<Ok>("/api/generate/video", req),
  generateSwap: (req: SwapGenReq) => post<Ok>("/api/generate/swap", req),
  /** 换人页最终提示词预览（与提交时服务端拼的一致） */
  previewSwapPrompt: (req: SwapPromptPreviewReq) => post<{ ok: boolean; prompt: string }>("/api/swap/preview-prompt", req),
};

export const batchApi = {
  status: (batchId = "") => get<BatchState>("/api/batch/status", { batch_id: batchId }),
  list: (p: { page?: number; page_size?: number; status?: string; q?: string } = {}) =>
    get<BatchListResponse>("/api/batch/list", p),
  cancel: (jobId = "") => post<Ok>("/api/batch/cancel", { job_id: jobId }),
  retry: (jobIds: string[]) => post<Ok>("/api/batch/retry", { job_ids: jobIds }),
  deleteItem: (jobId: string, batchId = "") => post<Ok>("/api/batch/item/delete", { job_id: jobId, batch_id: batchId }),
};

export const libraryApi = {
  page: (offset: number, limit = 24) => get<LibraryPage>("/api/library", { offset, limit }),
  recent: (limit = 4) => get<{ items: LibraryPage["items"] }>("/api/gallery", { limit }),
  workInfo: (url: string) => get<Record<string, unknown>>("/api/work-info", { url }),
  remove: (kind: string, name: string) => post<Ok>("/api/gallery/delete", { kind, name }),
  upload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return request<UploadResponse>("/api/upload", { method: "POST", body: fd });
  },
};

export const workflowApi = {
  list: () => get<WorkflowsResponse>("/api/workflows"),
  save: (name: string, config: WorkflowPreset) => post<Ok>("/api/workflows/save", { name, config }),
  remove: (name: string) => post<Ok>("/api/workflows/delete", { name }),
};

export const settingsApi = {
  save: (req: SettingsReq) => post<Ok>("/api/settings", req),
  uiState: () => get<{ state: Record<string, unknown> }>("/api/ui-state"),
  saveUiState: (state: Record<string, unknown>) => post<Ok>("/api/ui-state", { state }),
};

export const llmApi = {
  writePrompt: (req: { mode: string; images?: string[]; frame_role?: string; other_refs?: string[]; user_text?: string }) =>
    post<{ prompt: string }>("/api/ai-write-prompt", req),
  polish: (req: { mode: string; raw_text: string; has_ref_image?: boolean }) =>
    post<{ prompt: string }>("/api/polish-prompt", req),
  test: (req: { llm_api_base: string; llm_api_key: string; llm_model: string }) => post<Ok>("/api/llm/test", req),
  /** 换人页 AI 识别：传角色图 → role_desc / char_type / is_turnaround；传原视频 → target_desc / shot_note */
  analyzeMedia: (req: { role_image?: string; guide_video?: string }) =>
    post<{
      ok: boolean;
      role_desc?: string;
      char_type?: string;
      is_turnaround?: boolean;
      crop_warning?: string;
      target_desc?: string;
      shot_note?: string;
    }>("/api/analyze-media", req),
};

export const mcpApi = {
  status: () => get<McpStatus>("/api/mcp/status"),
  restart: () => post<Ok>("/api/mcp/restart"),
  stop: () => post<Ok>("/api/mcp/stop"),
  log: (lines: number) => get<McpLog>("/api/mcp/log", { lines }),
  openLog: () => post<{ ok: boolean; path: string; folder: string }>("/api/mcp/open-log"),
  autostart: () => get<McpAutostart>("/api/mcp/autostart"),
  setAutostart: (enabled: boolean) => post<McpAutostart & Ok>("/api/mcp/autostart", { enabled }),
};

/** 首次配置向导（旧接口路径不变，新增 /api/setup/hardware） */
export const setupApi = {
  hardware: () => get<HardwareReport>("/api/setup/hardware"),
  pickFolder: () => post<{ path: string }>("/api/pick-folder"),
  newbie: (path: string) => post<Ok & { models_dir: string }>("/api/setup-newbie", { path }),
  comfyui: (path: string) => post<Ok & { models_dir: string; linked_count: number }>("/api/setup-comfyui", { path }),
  downloadModels: (modelIds: string[]) => post<Ok>("/api/download-models", { model_ids: modelIds }),
};

export const updateApi = {
  localVersions: () => get<LocalVersions>("/api/local-versions"),
};
