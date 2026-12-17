/**
 * 图片页表单草稿（生成 + 图像编辑两个子模式）。
 * 本地 sessionStorage 即时保存，另由 lib/uiStateSync 同步到后端 /api/ui-state（换页 / 重启不丢）。
 */
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";
import type { UploadResponse } from "@/api/types";

export type Aspect = "9:16" | "3:4" | "16:9" | "1:1" | "21:9";
export type Megapixels = "4mp" | "8mp" | "16mp";
export type ImageSubmode = "gen" | "edit";
/** 图像编辑的画幅：follow = 跟随原图（提交时按原图宽高比就近取 9:16/3:4/1:1/16:9） */
export type EditAspect = "follow" | "9:16" | "3:4" | "16:9" | "1:1";

export const MAX_EDIT_REFS = 8; // 原图固定 <Picture 1>，参考图 <Picture 2..9>

export interface ImageDraftFields {
  submode: ImageSubmode;
  prompt: string;
  aspect: Aspect;
  megapixels: Megapixels;
  refs: UploadResponse[];
  workflow: string;
  seed: number;
  steps: number;
  editMain: UploadResponse | null;
  editRefs: UploadResponse[];
  editPrompt: string;
  editAspect: EditAspect;
}

interface ImageDraft extends ImageDraftFields {
  set: (patch: Partial<ImageDraftFields>) => void;
  reset: () => void;
}

export const imageDraftInitial: ImageDraftFields = {
  submode: "gen",
  prompt: "",
  aspect: "9:16",
  megapixels: "4mp",
  refs: [],
  workflow: "",
  seed: -1,
  steps: 0,
  editMain: null,
  editRefs: [],
  editPrompt: "",
  editAspect: "follow",
};

export const useImageDraft = create<ImageDraft>()(
  persist(
    (set) => ({ ...imageDraftInitial, set: (patch) => set(patch), reset: () => set(imageDraftInitial) }),
    { name: "tela-image-draft", storage: createJSONStorage(() => sessionStorage) },
  ),
);

/** 宽高比就近取编辑可用的四种画幅（对数距离，与旧版 detectEditAspect 一致） */
export function nearestEditAspect(width: number, height: number): Exclude<EditAspect, "follow"> {
  const r = width / height;
  const opts: [Exclude<EditAspect, "follow">, number][] = [
    ["9:16", 9 / 16],
    ["3:4", 3 / 4],
    ["1:1", 1],
    ["16:9", 16 / 9],
  ];
  let best: [Exclude<EditAspect, "follow">, number] = ["9:16", 9 / 16];
  for (const o of opts) if (Math.abs(Math.log(r / o[1])) < Math.abs(Math.log(r / best[1]))) best = o;
  return best[0];
}
