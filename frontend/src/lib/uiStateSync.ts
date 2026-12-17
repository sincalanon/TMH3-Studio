/**
 * 表单草稿同步到后端 /api/ui-state（旧版 scheduleUiStateSave 的新实现）。
 *
 * - 图片 / 视频 / 换人三个页面的草稿仍先存 sessionStorage（切页即时恢复），
 *   这里再防抖 1 秒写到后端 .tela-studio-userdata/ui_state.json，关掉应用、重启桌面壳后也能接着填。
 * - 写在 state 的 DRAFT_KEY 下面，其余键（旧版 /legacy/ 页面自己的缓存）原样保留。
 * - 启动时：本标签页的 sessionStorage 里没有这份草稿（新开 / 重启）才用后端的；
 *   用户已经动过的表单不会被后端旧数据覆盖。
 * - 后端只在机器指纹一致时返回缓存，换机不会带出原机参数。
 */
import { request } from "@/api/client";
import { settingsApi } from "@/api/endpoints";
import { useImageDraft } from "@/stores/imageDraft";
import { useSwapDraft } from "@/stores/swapDraft";
import { useVideoDraft } from "@/stores/videoDraft";

export const DRAFT_KEY = "tmh3_v2_drafts";
export const DRAFT_VERSION = 1;
const DEBOUNCE_MS = 1000;

interface SyncedStore {
  getState: () => object;
  setState: (s: Record<string, unknown>) => void;
  subscribe: (fn: () => void) => () => void;
}

const STORES: Record<string, { store: SyncedStore; sessionKey: string }> = {
  image: { store: useImageDraft as unknown as SyncedStore, sessionKey: "tela-image-draft" },
  video: { store: useVideoDraft as unknown as SyncedStore, sessionKey: "tmh3-video-draft" },
  swap: { store: useSwapDraft as unknown as SyncedStore, sessionKey: "tmh3-swap-draft" },
};

/** 去掉函数（set/reset 等），只留可序列化的表单字段 */
export function draftData(state: object): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(state)) if (typeof v !== "function") out[k] = v;
  return out;
}

/** 只接受当前 store 里已有、类型相同的字段，防止旧版本草稿把结构弄乱 */
export function sanitizeDraft(current: object, saved: unknown): Record<string, unknown> {
  if (!saved || typeof saved !== "object" || Array.isArray(saved)) return {};
  const cur = current as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(saved as Record<string, unknown>)) {
    if (!(k in cur) || typeof cur[k] === "function") continue;
    const a = cur[k];
    const sameType = a === null || v === null ? true : Array.isArray(a) ? Array.isArray(v) : typeof a === typeof v;
    if (sameType) out[k] = v;
  }
  return out;
}

let started = false;
let base: Record<string, unknown> = {};
let timer: ReturnType<typeof setTimeout> | undefined;

function snapshot(): Record<string, unknown> {
  const drafts: Record<string, unknown> = { v: DRAFT_VERSION };
  for (const [name, { store }] of Object.entries(STORES)) drafts[name] = draftData(store.getState());
  return { ...base, [DRAFT_KEY]: drafts };
}

function flush(keepalive = false) {
  if (timer) clearTimeout(timer);
  timer = undefined;
  const state = snapshot();
  if (keepalive) {
    // 关窗口时用 keepalive，请求在页面卸载后仍会发出
    void request("/api/ui-state", { method: "POST", body: JSON.stringify({ state }), keepalive: true }).catch(() => {});
  } else {
    void settingsApi.saveUiState(state).catch(() => {});
  }
}

function schedule() {
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => flush(), DEBOUNCE_MS);
}

/** 应用启动时调用一次 */
export async function startUiStateSync(): Promise<void> {
  if (started) return;
  started = true;
  const fresh: Record<string, boolean> = {};
  for (const [name, { sessionKey }] of Object.entries(STORES)) fresh[name] = sessionStorage.getItem(sessionKey) == null;
  try {
    const res = await settingsApi.uiState();
    const state = (res && typeof res === "object" && "state" in res ? res.state : {}) ?? {};
    const { [DRAFT_KEY]: drafts, ...rest } = state as Record<string, unknown>;
    base = rest;
    if (drafts && typeof drafts === "object") {
      for (const [name, { store, sessionKey }] of Object.entries(STORES)) {
        // 等待期间用户动过表单（sessionStorage 已有值）就不覆盖
        if (!fresh[name] || sessionStorage.getItem(sessionKey) != null) continue;
        const patch = sanitizeDraft(store.getState(), (drafts as Record<string, unknown>)[name]);
        if (Object.keys(patch).length) store.setState(patch);
      }
    }
  } catch {
    /* 后端没起来或没有缓存：照常用 sessionStorage */
  }
  for (const { store } of Object.values(STORES)) store.subscribe(schedule);
  window.addEventListener("pagehide", () => timer && flush(true));
}
