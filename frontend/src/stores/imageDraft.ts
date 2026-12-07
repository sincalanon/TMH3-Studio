/**
 * 图片生成表单草稿：切页面不丢失（旧版用 /api/ui-state 落盘，这里先放 sessionStorage，
 * Phase 4 设置中心接入后同步到后端 ui-state）。
 */
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { UploadResponse } from "@/api/types";

export type Aspect = "9:16" | "3:4" | "16:9" | "1:1" | "21:9";
export type Megapixels = "4mp" | "8mp" | "16mp";

interface ImageDraft {
  prompt: string;
  aspect: Aspect;
  megapixels: Megapixels;
  refs: UploadResponse[];
  workflow: string;
  seed: number;
  steps: number;
  set: (patch: Partial<Omit<ImageDraft, "set" | "reset">>) => void;
  reset: () => void;
}

const initial = {
  prompt: "",
  aspect: "9:16" as Aspect,
  megapixels: "4mp" as Megapixels,
  refs: [] as UploadResponse[],
  workflow: "",
  seed: -1,
  steps: 0,
};

export const useImageDraft = create<ImageDraft>()(
  persist(
    (set) => ({ ...initial, set: (patch) => set(patch), reset: () => set(initial) }),
    { name: "tela-image-draft", storage: createJSONStorage(() => sessionStorage) },
  ),
);
