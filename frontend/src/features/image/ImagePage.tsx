/**
 * 图片页（迁移自旧版 #panel-image），两个子模式：
 * - 🎨 生成：提交 /api/generate/image；steps=0 自动、seed=-1 随机、ref_images 最多 9 张（<Picture 1..9>）。
 * - ✏️ 图像编辑：原图固定 <Picture 1>，参考图 <Picture 2..9>，同样走 /api/generate/image
 *   （ref_images = [原图, ...参考图]）；本地引擎是重绘式编辑，不支持局部涂抹。
 * 两个提示词框都支持输入 @ 唤起素材列表。
 */
import { useMutation } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { MentionTextarea, type MentionTextareaHandle, mentionItemsFromRefs } from "@/components/ui/MentionTextarea";
import { mediaUrl } from "@/api/client";
import { libraryApi, llmApi, taskApi } from "@/api/endpoints";
import { LivePanel } from "@/components/LivePanel";
import { RecentWorks } from "@/components/RecentWorks";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { useStatus, useTask, useWorkflows } from "@/hooks/queries";
import { type Aspect, type Megapixels, useImageDraft } from "@/stores/imageDraft";
import { ImageEditPanel, buildEditRequest } from "./ImageEditPanel";

const ASPECTS: { v: Aspect; w: number; h: number }[] = [
  { v: "9:16", w: 18, h: 32 },
  { v: "3:4", w: 24, h: 32 },
  { v: "16:9", w: 34, h: 19 },
  { v: "1:1", w: 28, h: 28 },
  { v: "21:9", w: 38, h: 16 },
];
const MPS: { v: Megapixels; label: string }[] = [
  { v: "4mp", label: "2K · 4MP" },
  { v: "8mp", label: "4K · 8MP" },
  { v: "16mp", label: "5K · 16MP" },
];
const TEMPLATES = [
  { name: "古风侠女全身底图", text: "全身照，正面站立，一位身着青色汉服的古风侠女，手持长剑，背景是烟雨江南的青石小巷，柔和自然光，电影级质感" },
  { name: "杂志级高级棚拍", text: "高端时尚杂志封面棚拍，模特半身像，简洁灰色背景，柔光箱布光，85mm 镜头，细腻皮肤质感，商业广告品质" },
];
const MAX_REFS = 9;

export function ImagePage() {
  const d = useImageDraft();
  const { data: wf } = useWorkflows();
  const { data: status } = useStatus();
  const { data: task } = useTask();
  const fileRef = useRef<HTMLInputElement>(null);
  const promptRef = useRef<MentionTextareaHandle>(null);
  const [uploading, setUploading] = useState(false);
  const isEdit = d.submode === "edit";

  const imageWorkflows = Object.entries(wf?.workflows ?? {}).filter(([, w]) => w.kind === "image");

  const submit = useMutation({
    mutationFn: async () =>
      isEdit
        ? taskApi.generateImage(await buildEditRequest(useImageDraft.getState()))
        : taskApi.generateImage({
        prompt: d.prompt.trim(),
        aspect: d.aspect,
        megapixels: d.megapixels,
        ref_images: d.refs.map((r) => r.path),
        workflow: d.workflow,
        seed: d.seed,
        steps: d.steps,
      }),
  });

  const aiWrite = useMutation({
    mutationFn: () => llmApi.writePrompt({ mode: "image", images: d.refs.map((r) => r.path), user_text: d.prompt }),
    onSuccess: (r) => d.set({ prompt: r.prompt }),
  });

  async function onFiles(files: FileList | null) {
    if (!files?.length) return;
    setUploading(true);
    try {
      const room = MAX_REFS - d.refs.length;
      const uploaded = await Promise.all(Array.from(files).slice(0, room).map((f) => libraryApi.upload(f)));
      d.set({ refs: [...useImageDraft.getState().refs, ...uploaded] });
    } finally {
      setUploading(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  const insertTag = (i: number) => promptRef.current?.insert(`<Picture ${i + 1}>`);
  const ready = isEdit ? !!d.editMain && d.editPrompt.trim().length > 0 : d.prompt.trim().length > 0;
  const canSubmit = ready && !submit.isPending && !task?.running;

  return (
    <div className="gen-layout">
      <div>
        <div className="seg" style={{ marginBottom: 14 }}>
          <button className={!isEdit ? "active" : ""} onClick={() => d.set({ submode: "gen" })}>
            🎨 生成图片
          </button>
          <button className={isEdit ? "active" : ""} onClick={() => d.set({ submode: "edit" })}>
            ✏️ 图像编辑
          </button>
        </div>
        {isEdit ? (
          <ImageEditPanel />
        ) : (
        <>
        <Card
          step={1}
          title="描述想生成的画面"
          extra={
            <button
              className="btn sm"
              disabled={!status?.llm_enabled || aiWrite.isPending}
              title={status?.llm_enabled ? "让大模型看参考图写提示词" : "先在 设置 → AI 识别 填写接口"}
              onClick={() => aiWrite.mutate()}
            >
              🤖 {aiWrite.isPending ? "AI 写作中…" : "AI 写提示词"}
            </button>
          }
        >
          <div className="hint" style={{ marginBottom: 10 }}>
            💡 写法诀窍：直接用自然句子写「景别 + 人物穿搭材质 + 场景光线」；若用来做换人底图，开头写“全身照，正面站立”效果最稳！
          </div>
          <MentionTextarea
            handleRef={promptRef}
            className="prompt-box"
            value={d.prompt}
            items={mentionItemsFromRefs(d.refs)}
            placeholder="例如：一位穿白色羊毛大衣的女生站在雪后的东京街头，黄昏暖光，85mm 人像镜头…（有参考图时输入 @ 可插入素材标签）"
            onChange={(v) => d.set({ prompt: v })}
          />
          <div className="row" style={{ marginTop: 10 }}>
            {TEMPLATES.map((t) => (
              <button key={t.name} className="btn sm" onClick={() => d.set({ prompt: t.text })}>
                {t.name}
              </button>
            ))}
          </div>
          <ErrorBox error={aiWrite.error} />
        </Card>

        <Card step={2} title="选择画面比例与清晰度">
          <div className="aspect-grid">
            {ASPECTS.map((a) => (
              <button key={a.v} className={`aspect-opt ${d.aspect === a.v ? "active" : ""}`} onClick={() => d.set({ aspect: a.v })}>
                <span className="aspect-shape" style={{ width: a.w, height: a.h }} />
                {a.v}
              </button>
            ))}
          </div>
          <div className="seg" style={{ marginTop: 12 }}>
            {MPS.map((m) => (
              <button key={m.v} className={d.megapixels === m.v ? "active" : ""} onClick={() => d.set({ megapixels: m.v })}>
                {m.label}
              </button>
            ))}
          </div>
        </Card>

        <Card step={3} title={`可选：参考图（支持 1~${MAX_REFS} 张多参组合）`} extra={<span className="muted" style={{ fontSize: 12 }}>点标签可插入提示词</span>}>
          <div className="refs">
            {d.refs.map((r, i) => (
              <div className="ref-tile" key={r.path}>
                <img src={mediaUrl(r.url)} alt={r.orig_name} />
                <span className="tag" style={{ cursor: "pointer" }} onClick={() => insertTag(i)}>
                  Picture {i + 1}
                </span>
                <button className="x" onClick={() => d.set({ refs: d.refs.filter((_, j) => j !== i) })} aria-label="移除">
                  ×
                </button>
              </div>
            ))}
            {d.refs.length < MAX_REFS && (
              <label className="ref-tile ref-add">
                {uploading ? "上传中…" : "＋\n添加图片"}
                <input ref={fileRef} type="file" accept="image/*" multiple hidden onChange={(e) => void onFiles(e.target.files)} />
              </label>
            )}
          </div>
        </Card>
        </>
        )}

        <Card>
          <div className="field" style={{ marginBottom: 12 }}>
            <label>方案（留空 = 自动推荐：系统按素材自动匹配模型）</label>
            <select value={d.workflow} onChange={(e) => d.set({ workflow: e.target.value })}>
              <option value="">自动推荐（默认）</option>
              {imageWorkflows.map(([k, w]) => (
                <option key={k} value={k}>
                  {w.label || k}
                </option>
              ))}
            </select>
          </div>
          <details className="adv">
            <summary>⚙️ 高级微调（{isEdit ? "清晰度 / " : ""}步数 / 种子）</summary>
            {isEdit && (
              <div className="seg" style={{ marginTop: 10 }}>
                {MPS.map((m) => (
                  <button key={m.v} className={d.megapixels === m.v ? "active" : ""} onClick={() => d.set({ megapixels: m.v })}>
                    {m.label}
                  </button>
                ))}
              </div>
            )}
            <div className="grid-2" style={{ marginTop: 10 }}>
              <div className="field">
                <label>采样步数（0 = 自动）</label>
                <input type="number" min={0} max={60} value={d.steps} onChange={(e) => d.set({ steps: Number(e.target.value) || 0 })} />
              </div>
              <div className="field">
                <label>随机种子（-1 = 随机）</label>
                <input type="number" value={d.seed} onChange={(e) => d.set({ seed: Number(e.target.value) })} />
              </div>
            </div>
          </details>
          <div style={{ marginTop: 14 }}>
            <button className="btn primary block" disabled={!canSubmit} onClick={() => submit.mutate()}>
              {isEdit ? "✏️ " : "🎨 "}
              {task?.running ? "已有任务在执行…" : submit.isPending ? "提交中…" : isEdit ? "生成编辑图" : "生成超清大图"}
            </button>
          </div>
          <div style={{ marginTop: 10 }}>
            <ErrorBox error={submit.error} />
          </div>
        </Card>
      </div>
      <div>
        <LivePanel kind="image" />
        <div style={{ marginTop: 16 }}>
          <RecentWorks />
        </div>
      </div>
    </div>
  );
}
