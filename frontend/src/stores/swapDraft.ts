/**
 * 视频换人表单草稿（切页面不丢失，sessionStorage；lib/uiStateSync 另同步到后端 /api/ui-state）。字段与 /api/generate/swap（SwapGenReq）一一对应。
 * 两种模式：ref2va = H3 Ref2VA 换人（原有链路）；viggle = Viggle Remake（原视频不用打码、不串发型和衣服）。
 */
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { SwapEngine, UploadResponse } from "@/api/types";

export type CharType = "realistic" | "cartoon_3d" | "anime";
export type SwapAudio = "auto" | "forced" | "generate" | "none";

interface SwapDraft {
  engine: SwapEngine;
  role: UploadResponse | null;
  guide: UploadResponse | null;
  extras: UploadResponse[];
  roleDesc: string;
  targetDesc: string;
  charType: CharType;
  turnaround: boolean;
  promptStyle: "concise" | "h3_6section";
  manualPrompt: boolean;
  customPrompt: string;
  durationMode: "preview_5s" | "full";
  startSec: number;
  size: string;
  blurMode: "none" | "head_only" | "full_body";
  audioMode: SwapAudio;
  guideMp: string;
  keepBg: boolean;
  codecopsd: boolean;
  pinFrame: number; // Viggle：-1 = 不锁关键帧
  viggleMp: "" | "0.57";
  workflow: string;
  checkpoint: string;
  steps: number;
  seed: number;
  extraArgs: string;
  set: (patch: Partial<Omit<SwapDraft, "set" | "reset">>) => void;
  reset: () => void;
}

const initial = {
  engine: "ref2va" as SwapEngine,
  role: null,
  guide: null,
  extras: [] as UploadResponse[],
  roleDesc: "",
  targetDesc: "",
  charType: "realistic" as CharType,
  turnaround: false,
  promptStyle: "concise" as const,
  manualPrompt: false,
  customPrompt: "",
  durationMode: "preview_5s" as const,
  startSec: 4,
  size: "auto",
  blurMode: "none" as const,
  audioMode: "auto" as SwapAudio,
  guideMp: "auto",
  keepBg: true,
  codecopsd: false,
  pinFrame: -1,
  viggleMp: "" as const,
  workflow: "",
  checkpoint: "auto",
  steps: 0,
  seed: 1489,
  extraArgs: "",
};

export const useSwapDraft = create<SwapDraft>()(
  persist(
    (set) => ({
      ...initial,
      set: (patch) => set(patch),
      reset: () => set(initial),
    }),
    { name: "tmh3-swap-draft", storage: createJSONStorage(() => sessionStorage) },
  ),
);
