/**
 * 统一 HTTP 客户端。
 * - 所有请求带 X-Tela-Source: local，后端据此把任务标注为「本地」来源（MCP 桥接会带 mcp）。
 * - FastAPI 的 {detail} 错误统一转成 ApiError，界面直接展示中文提示。
 */
export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? "";

async function parseError(res: Response): Promise<ApiError> {
  let msg = `请求失败（HTTP ${res.status}）`;
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") msg = body.detail;
    else if (Array.isArray(body.detail)) msg = body.detail.map((d: { msg?: string }) => d.msg ?? "").join("；");
  } catch {
    /* 非 JSON 错误体，保留默认文案 */
  }
  return new ApiError(msg, res.status);
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Tela-Source", "local");
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(BASE + path, { ...init, headers });
  if (!res.ok) throw await parseError(res);
  return (await res.json()) as T;
}

export const get = <T>(path: string, params?: Record<string, string | number | boolean | undefined>) => {
  const qs = params
    ? "?" +
      new URLSearchParams(
        Object.entries(params)
          .filter(([, v]) => v !== undefined && v !== "")
          .map(([k, v]) => [k, String(v)]),
      ).toString()
    : "";
  return request<T>(path + qs);
};

export const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

/** 作品/素材 URL（/outputs/...）在开发代理与生产同源下都可直接用 */
export const mediaUrl = (url: string) => (url.startsWith("http") ? url : BASE + url);
