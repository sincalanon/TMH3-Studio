/**
 * 视频生成表单草稿（切页面不丢失，sessionStorage；lib/uiStateSync 另同步到后端 /api/ui-state）。
 * 三个子模式各自保留提示词，互不串改（与旧版 STATE.videoSubPrompts 行为一致）。
 */
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { UploadResponse } from "@/api/types";

/** extend = 视频续写（tela ≥ 0.5.21 的 --extend） */
export type VideoSubmode = "standard" | "multiref" | "fl2va" | "extend";
export type AudioMode = "generate" | "forced" | "custom_file" | "none";
/** 采样加速：auto = 按 LoRA 自动；anyflow2 = NVIDIA AnyFlow 2.0 四步（tela ≥ 0.5.6） */
export type Accel = "auto" | "anyflow2";
/** 生成后超分：off | x2（tela ≥ 0.5.19）| x4（tela ≥ 0.5.20），RelayVSR */
export type Upscale = "off" | "x2" | "x4";

/** 多参素材：上传结果 + 该素材送入模型的分辨率（"" = 自动；视频即 --ref clip.mp4:Xmp） */
export interface RefItem extends UploadResponse {
  mp: string;
}

interface VideoDraft {
  submode: VideoSubmode;
  prompts: Record<VideoSubmode, string>;
  refImage: UploadResponse | null; // 标准模式：单图驱动（可选）
  refs: RefItem[]; // 多参模式：图片 / 视频 / 音频，顺序即 <Picture N>/<Video N>/<Audio N> 编号
  first: UploadResponse | null; // 首尾帧
  last: UploadResponse | null;
  audioFile: UploadResponse | null;
  /** 视频续写：原视频（上传或从作品库选；作品库的 path 即 /outputs/... URL，服务端负责换成本地路径） */
  extendSrc: UploadResponse | null;
  /** 衔接段帧数：0 = 自动 39 帧（约 1.6 秒），可选 90 / 141 */
  extendAnchor: number;
  extendKeepAudio: boolean;
  extendJoin: boolean;
  ratio: string;
  res: number;
  seconds: number;
  audioMode: AudioMode;
  workflow: string;
  checkpoint: string; // "auto" = 按玩法自动选模型
  accel: Accel;
  upscale: Upscale;
  seed: number;
  steps: number;
  extraArgs: string;
  set: (patch: Partial<Omit<VideoDraft, "set" | "setPrompt" | "moveRef" | "reset">>) => void;
  setPrompt: (text: string) => void;
  moveRef: (from: number, to: number) => void;
  reset: () => void;
}

const initial = {
  submode: "standard" as VideoSubmode,
  prompts: { standard: "", multiref: "", fl2va: "", extend: "" },
  refImage: null,
  refs: [] as RefItem[],
  first: null,
  last: null,
  audioFile: null,
  extendSrc: null,
  extendAnchor: 0,
  extendKeepAudio: true,
  extendJoin: true,
  ratio: "16:9",
  res: 360,
  seconds: 5,
  audioMode: "generate" as AudioMode,
  workflow: "",
  checkpoint: "auto",
  accel: "auto" as Accel,
  upscale: "off" as Upscale,
  seed: -1,
  steps: 0,
  extraArgs: "",
};

export const useVideoDraft = create<VideoDraft>()(
  persist(
    (set, get) => ({
      ...initial,
      set: (patch) => set(patch),
      setPrompt: (text) => set({ prompts: { ...get().prompts, [get().submode]: text } }),
      moveRef: (from, to) => {
        const refs = [...get().refs];
        if (to < 0 || to >= refs.length || from === to) return;
        const [it] = refs.splice(from, 1);
        if (!it) return;
        refs.splice(to, 0, it);
        set({ refs });
      },
      reset: () => set(initial),
    }),
    { name: "tmh3-video-draft", storage: createJSONStorage(() => sessionStorage) },
  ),
);

/** 画幅 + 分辨率档位（短边像素）→ 实际渲染尺寸；与旧版 updateVideoSize 一致：对齐 32、最小 256 */
export function videoSize(ratio: string, shortSide: number): { w: number; h: number; size: string } {
  const [rw = 16, rh = 9] = ratio.split(":").map(Number);
  const align = (v: number) => Math.max(256, Math.round(v / 32) * 32);
  const [w0, h0] = rw >= rh ? [(shortSide * rw) / rh, shortSide] : [shortSide, (shortSide * rh) / rw];
  const w = align(w0);
  const h = align(h0);
  return { w, h, size: `${w}x${h}` };
}

/** 按顺序给多参素材编号：图片 <Picture N>、视频 <Video N>、音频 <Audio N> */
export function refTags(refs: Pick<UploadResponse, "media_type">[]): string[] {
  const n = { image: 0, video: 0, audio: 0 };
  return refs.map((r) => {
    n[r.media_type] += 1;
    return r.media_type === "video" ? `<Video ${n.video}>` : r.media_type === "audio" ? `<Audio ${n.audio}>` : `<Picture ${n.image}>`;
  });
}
