/**
 * ✏️ 图像编辑子模式（迁移自旧版 v1.2.0 #img-box-edit）。
 * ① 原图（必填 1 张，固定 <Picture 1>）| 参考图（最多 8 张，<Picture 2..9>）
 * ② 描述怎么改（输入 @ 唤起素材列表，或点缩略图插入标签）+ 快捷句
 * ③ 画幅：默认跟随原图（就近取 9:16/3:4/1:1/16:9）
 * 提交仍走 /api/generate/image，ref_images = [原图, ...参考图]；重绘式编辑，不支持局部涂抹。
 */
import { useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { libraryApi } from "@/api/endpoints";
import type { UploadResponse } from "@/api/types";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { MentionTextarea, type MentionItem, type MentionTextareaHandle } from "@/components/ui/MentionTextarea";
import { type EditAspect, type ImageDraftFields, MAX_EDIT_REFS, nearestEditAspect, useImageDraft } from "@/stores/imageDraft";

const EDIT_ASPECTS: { v: EditAspect; w: number; h: number }[] = [
  { v: "follow", w: 0, h: 0 },
  { v: "9:16", w: 18, h: 32 },
  { v: "3:4", w: 24, h: 32 },
  { v: "16:9", w: 34, h: 19 },
  { v: "1:1", w: 28, h: 28 },
];

const CHIPS = [
  { label: "👤 保留人物", text: "保留人物长相与姿势，仅更换背景与光线。" },
  { label: "🌃 换背景", text: "保持构图与主体，把背景换成雨夜霓虹街头。" },
  { label: "👗 换服装", text: "保持人物与场景，把服装材质改为哑光黑色皮质。" },
  { label: "💡 调光线", text: "保留画面内容，改为电影级逆光与柔和地面反光。" },
];

export function editMentionItems(main: UploadResponse | null, refs: UploadResponse[]): MentionItem[] {
  const out: MentionItem[] = [];
  if (main) out.push({ tag: "<Picture 1>", label: "图片1 · 原图", name: main.orig_name, thumb: main.url, kind: "image" });
  refs.forEach((r, i) =>
    out.push({ tag: `<Picture ${i + 2}>`, label: `图片${i + 2}`, name: r.orig_name, thumb: r.url, kind: "image" }),
  );
  return out;
}

/** 先看上传接口探到的宽高，没有再在浏览器里读图片尺寸 */
async function detectAspect(main: UploadResponse): Promise<Exclude<EditAspect, "follow">> {
  const w = Number(main.meta?.width ?? 0);
  const h = Number(main.meta?.height ?? 0);
  if (w > 0 && h > 0) return nearestEditAspect(w, h);
  return new Promise((resolve) => {
    const im = new Image();
    im.onload = () => resolve(im.naturalWidth && im.naturalHeight ? nearestEditAspect(im.naturalWidth, im.naturalHeight) : "9:16");
    im.onerror = () => resolve("9:16");
    im.src = mediaUrl(main.url);
  });
}

export async function buildEditRequest(d: ImageDraftFields) {
  if (!d.editMain) throw new Error("请先上传要编辑的原图");
  const prompt = d.editPrompt.trim();
  if (!prompt) throw new Error("请描述你想怎么改");
  const aspect = d.editAspect === "follow" ? await detectAspect(d.editMain) : d.editAspect;
  return {
    prompt,
    aspect,
    megapixels: d.megapixels,
    ref_images: [d.editMain.path, ...d.editRefs.map((r) => r.path)],
    workflow: d.workflow,
    seed: d.seed,
    steps: d.steps,
  };
}

function Tile({ item, tag, main, onInsert, onRemove }: { item: UploadResponse; tag: string; main?: boolean; onInsert: () => void; onRemove: () => void }) {
  return (
    <div className="ref-tile">
      <img src={mediaUrl(item.url)} alt={item.orig_name} onClick={onInsert} style={{ cursor: "pointer" }} title="点击插入标签" />
      <span className={`tag ${main ? "main" : ""}`} style={{ cursor: "pointer" }} onClick={onInsert}>
        {tag}
      </span>
      <button className="x" onClick={onRemove} aria-label="移除">
        ×
      </button>
    </div>
  );
}

export function ImageEditPanel() {
  const d = useImageDraft();
  const promptRef = useRef<MentionTextareaHandle>(null);
  const mainFile = useRef<HTMLInputElement>(null);
  const refFile = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"" | "main" | "ref">("");
  const [err, setErr] = useState<unknown>(null);

  async function upload(files: FileList | null, which: "main" | "ref") {
    if (!files?.length) return;
    setBusy(which);
    setErr(null);
    try {
      const first = files[0];
      if (which === "main" && first) {
        const u = await libraryApi.upload(first);
        d.set({ editMain: u });
      } else if (which === "ref") {
        const room = MAX_EDIT_REFS - useImageDraft.getState().editRefs.length;
        const ups = await Promise.all(Array.from(files).slice(0, room).map((f) => libraryApi.upload(f)));
        d.set({ editRefs: [...useImageDraft.getState().editRefs, ...ups] });
      }
    } catch (e) {
      setErr(e);
    } finally {
      setBusy("");
      if (mainFile.current) mainFile.current.value = "";
      if (refFile.current) refFile.current.value = "";
    }
  }

  const insert = (n: number) => promptRef.current?.insert(`<Picture ${n}>`);

  return (
    <>
      <Card step={1} title="上传图像" extra={<span className="muted" style={{ fontSize: 12 }}>原图 + 参考图，最多 9 张</span>}>
        <div className="hint" style={{ marginBottom: 12 }}>
          🧩 竖线左侧是要编辑的原图，固定为「图片1」；右侧可追加人物 / 服装 / 场景参考图。点缩略图即可把标签插入下方提示词。
        </div>
        <div className="edit-trays">
          <div>
            <div className="col-label">原图（要编辑的图片）</div>
            <div className="col-hint" style={{ color: "var(--danger, #ef4444)" }}>
              必填 1 张
            </div>
            <div className="refs">
              {d.editMain ? (
                <Tile item={d.editMain} tag="图片1" main onInsert={() => insert(1)} onRemove={() => d.set({ editMain: null })} />
              ) : (
                <label className="ref-tile ref-add">
                  {busy === "main" ? "上传中…" : "＋\n上传原图"}
                  <input ref={mainFile} type="file" accept="image/*" hidden onChange={(e) => void upload(e.target.files, "main")} />
                </label>
              )}
            </div>
          </div>
          <div className="divider" />
          <div>
            <div className="col-label">可选：参考图（人物 / 服装 / 场景）</div>
            <div className="col-hint" style={{ color: "#d97706" }}>
              最多 {MAX_EDIT_REFS} 张 · 图片2 至图片{MAX_EDIT_REFS + 1}
            </div>
            <div className="refs">
              {d.editRefs.map((r, i) => (
                <Tile
                  key={r.path}
                  item={r}
                  tag={`图片${i + 2}`}
                  onInsert={() => insert(i + 2)}
                  onRemove={() => d.set({ editRefs: d.editRefs.filter((_, j) => j !== i) })}
                />
              ))}
              {d.editRefs.length < MAX_EDIT_REFS && (
                <label className="ref-tile ref-add">
                  {busy === "ref" ? "上传中…" : "＋\n添加参考"}
                  <input ref={refFile} type="file" accept="image/*" multiple hidden onChange={(e) => void upload(e.target.files, "ref")} />
                </label>
              )}
            </div>
          </div>
        </div>
        <ErrorBox error={err} />
      </Card>

      <Card step={2} title="描述你想怎么改">
        <MentionTextarea
          handleRef={promptRef}
          className="prompt-box"
          style={{ minHeight: 120 }}
          value={d.editPrompt}
          items={editMentionItems(d.editMain, d.editRefs)}
          placeholder="用自然语言说清改什么、保留什么；输入 @ 可唤起素材列表，或点击上方图片插入标签"
          onChange={(v) => d.set({ editPrompt: v })}
        />
        <div className="row" style={{ marginTop: 10, flexWrap: "wrap" }}>
          {CHIPS.map((c) => (
            <button key={c.label} className="btn sm" onClick={() => d.set({ editPrompt: c.text })}>
              {c.label}
            </button>
          ))}
        </div>
      </Card>

      <Card step={3} title="选择画面比例" extra={<span className="muted" style={{ fontSize: 12 }}>默认跟随原图</span>}>
        <div className="aspect-grid">
          {EDIT_ASPECTS.map((a) => (
            <button key={a.v} className={`aspect-opt ${d.editAspect === a.v ? "active" : ""}`} onClick={() => d.set({ editAspect: a.v })}>
              {a.v === "follow" ? <span style={{ fontSize: 13, fontWeight: 600 }}>跟随原图</span> : <span className="aspect-shape" style={{ width: a.w, height: a.h }} />}
              {a.v === "follow" ? "" : a.v}
            </button>
          ))}
        </div>
        <p className="muted" style={{ fontSize: 12, marginTop: 8 }}>
          本地引擎为重绘式编辑：整图按描述重新生成，靠参考图引导保留内容，不支持局部涂抹。
        </p>
      </Card>
    </>
  );
}
