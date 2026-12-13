/**
 * 视频换人（迁移自旧版 #panel-swap），提交 /api/generate/swap，字段与旧版一致，另加两种模式：
 * - Ref2VA：H3 Ref2VA 换人（原有链路，可柔化原脸、可加 LoRA / CodecOPSD）。
 * - Viggle Remake：tela --preset viggle-remake，原视频不用打码、不串发型和衣服；需单独的 viggle_remake_swap 主模型。
 * 最终提示词由服务端 /api/swap/preview-prompt 拼出，和提交时完全一致；可切到手动编辑。
 */
import { keepPreviousData, useMutation, useQuery } from "@tanstack/react-query";
import { useDeferredValue, useRef, useState } from "react";
import { mediaUrl } from "@/api/client";
import { libraryApi, llmApi, taskApi } from "@/api/endpoints";
import type { SwapEngine } from "@/api/types";
import { LivePanel } from "@/components/LivePanel";
import { RecentWorks } from "@/components/RecentWorks";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { SlotUpload } from "@/components/ui/SlotUpload";
import { useEngineCaps, useStatus, useTask, useWorkflows } from "@/hooks/queries";
import { type CharType, type SwapAudio, useSwapDraft } from "@/stores/swapDraft";

const ENGINES: { v: SwapEngine; label: string; desc: string }[] = [
  {
    v: "ref2va",
    label: "🎭 Ref2VA 换人",
    desc: "H3 Ref2VA：角色图 + 原视频，可柔化原脸、叠加 LoRA，用现有视频主模型即可",
  },
  {
    v: "viggle",
    label: "✨ Viggle Remake",
    desc: "换没打码的原视频，不串发型和衣服；6 步固定采样，需单独下载 Viggle 换人模型（INT8 21 GB / INT4 11.8 GB）",
  },
];
const CHAR_TYPES: { v: CharType; label: string }[] = [
  { v: "realistic", label: "🧑 真人写实" },
  { v: "cartoon_3d", label: "🦖 3D 卡通 / Q 版" },
  { v: "anime", label: "🎨 二次元动漫" },
];
const SIZES = [
  { v: "auto", label: "自动匹配原视频" },
  { v: "736x1312", label: "9:16 竖屏 (736×1312)" },
  { v: "1280x704", label: "16:9 横屏 (1280×704)" },
  { v: "736x1024", label: "3:4 竖屏 (736×1024)" },
  { v: "1024x1024", label: "1:1 方形 (1024×1024)" },
];
const AUDIO: { v: SwapAudio; label: string; viggle: boolean }[] = [
  { v: "auto", label: "智能保留原声（无声时 AI 配音）", viggle: true },
  { v: "forced", label: "强制锁定原视频音轨", viggle: false },
  { v: "generate", label: "让 AI 重新生成立体声", viggle: false },
  { v: "none", label: "静音输出", viggle: true },
];
const VIGGLE_MAX_SECONDS = 9.4;

export function SwapPage() {
  const d = useSwapDraft();
  const { data: status } = useStatus();
  const { data: task } = useTask();
  const { data: caps } = useEngineCaps();
  const { data: wf } = useWorkflows();
  const extraInput = useRef<HTMLInputElement>(null);
  const [extraBusy, setExtraBusy] = useState(false);
  const [aiNote, setAiNote] = useState("");

  const viggle = d.engine === "viggle";
  const models = status?.models;
  const viggleModels = models?.available_viggle ?? [];
  const ref2vaModels = (models?.available_dit ?? []).filter((m) => m.role === "ref2va" || m.role === "general");
  const maxExtras = viggle ? 3 : 6;
  const extras = d.extras.slice(0, maxExtras);
  const guideMeta = (d.guide?.meta ?? {}) as { duration?: number; has_audio?: boolean; width?: number; height?: number };
  const guideDur = Number(guideMeta.duration || 0);
  const audioMode: SwapAudio = viggle && !AUDIO.find((a) => a.v === d.audioMode)?.viggle ? "auto" : d.audioMode;
  const swapWorkflows = Object.entries(wf?.workflows ?? {}).filter(([, x]) => x.kind === "swap");

  // 最终提示词预览：服务端拼（与提交时一致），输入停顿后再请求
  const previewReq = useDeferredValue({
    swap_engine: d.engine,
    role_desc: d.roleDesc,
    target_desc: d.targetDesc,
    char_type: d.charType,
    prompt_style: d.promptStyle,
    is_turnaround: d.turnaround,
    keep_bg: d.keepBg,
    blur_mode: viggle ? "none" : d.blurMode,
    audio_mode: audioMode,
    extra_count: extras.length,
    pin_frame: viggle ? d.pinFrame : -1,
  });
  const preview = useQuery({
    queryKey: ["swapPreview", previewReq],
    queryFn: () => taskApi.previewSwapPrompt(previewReq),
    placeholderData: keepPreviousData,
    enabled: !d.manualPrompt,
    staleTime: 60_000,
  });
  const shownPrompt = d.manualPrompt ? d.customPrompt : (preview.data?.prompt ?? "");

  const aiRole = useMutation({
    mutationFn: () => llmApi.analyzeMedia({ role_image: d.role?.path ?? "" }),
    onSuccess: (r) => {
      d.set({
        roleDesc: r.role_desc || d.roleDesc,
        charType: (["realistic", "cartoon_3d", "anime"].includes(r.char_type ?? "") ? r.char_type : d.charType) as CharType,
        turnaround: r.is_turnaround ?? d.turnaround,
      });
      setAiNote(r.crop_warning || "已根据角色图填写外观描述，可再手动修改");
    },
  });
  const aiTarget = useMutation({
    mutationFn: () => llmApi.analyzeMedia({ guide_video: d.guide?.path ?? "" }),
    onSuccess: (r) => {
      d.set({ targetDesc: r.target_desc ?? "" });
      setAiNote(r.shot_note || "已识别要替换的人物");
    },
  });

  const submit = useMutation({
    mutationFn: () =>
      taskApi.generateSwap({
        swap_engine: d.engine,
        role_image: d.role?.path ?? "",
        guide_video: d.guide?.path ?? "",
        extra_ref_images: extras.map((x) => x.path),
        role_desc: d.roleDesc.trim(),
        target_desc: d.targetDesc.trim(),
        custom_prompt: d.manualPrompt ? d.customPrompt.trim() : "",
        char_type: d.charType,
        prompt_style: d.promptStyle,
        is_turnaround: d.turnaround,
        keep_bg: d.keepBg,
        blur_mode: viggle ? "none" : d.blurMode,
        guide_mp: d.guideMp,
        duration_mode: d.durationMode,
        start_sec: d.startSec,
        size: d.size,
        audio_mode: audioMode,
        use_codecopsd: !viggle && d.codecopsd,
        pin_frame: viggle ? d.pinFrame : -1,
        viggle_mp: viggle ? d.viggleMp : "",
        workflow: viggle ? "" : d.workflow,
        checkpoint: d.checkpoint || "auto",
        steps: viggle ? 0 : d.steps,
        seed: d.seed,
        extra_args: d.extraArgs,
      }),
  });

  const pinFrames = d.durationMode === "preview_5s" ? 122 : Math.round(Math.min(guideDur || VIGGLE_MAX_SECONDS, VIGGLE_MAX_SECONDS) * 24);
  const missing = !d.role
    ? "请上传角色参考图"
    : !d.guide
      ? "请上传原视频"
      : !d.roleDesc.trim() && !(d.manualPrompt && d.customPrompt.trim())
        ? "请描述要换成的角色"
        : d.manualPrompt && !d.customPrompt.trim()
          ? "手动提示词为空"
          : viggle && !viggleModels.length
            ? "请先在模型管家下载 Viggle Remake 换人模型"
            : viggle && d.pinFrame >= pinFrames
              ? `锁定帧号需小于 ${pinFrames}`
              : "";
  const canSubmit = !missing && !submit.isPending && !task?.running;
  const result = task?.last_result?.kind === "swap" ? task.last_result : null;

  return (
    <div className="gen-layout">
      <div>
        <Card step={1} title="选择换人模式">
          <div className="seg wide">
            {ENGINES.map((e) => (
              <button
                key={e.v}
                className={d.engine === e.v ? "active" : ""}
                onClick={() => d.set({ engine: e.v, checkpoint: "auto" })}
              >
                {e.label}
              </button>
            ))}
          </div>
          <div className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>{ENGINES.find((e) => e.v === d.engine)?.desc}</div>
          {viggle && !viggleModels.length && (
            <div className="hint warn" style={{ marginTop: 10 }}>
              ⚠ 还没有 Viggle Remake 换人模型：请在『设置 → 模型管家』下载「Viggle Remake 换人模型 INT8」（24 GB 显存）或「INT4（低显存）」。
            </div>
          )}
          {!viggle && models && models.ready_for_swap === false && (
            <div className="hint warn" style={{ marginTop: 10 }}>⚠ 换人所需模型未装齐（Ref2VA 主模型 / 文本编码器 / VAE），请先到模型管家补齐。</div>
          )}
        </Card>

        <Card step={2} title="上传角色图与原视频">
          <div className="row" style={{ gap: 16, alignItems: "flex-start", flexWrap: "wrap" }}>
            <SlotUpload label="角色参考图（<Picture 1>）" value={d.role} accept="image/*" onChange={(v) => d.set({ role: v })} />
            <SlotUpload label="原视频（<Video 1>）" value={d.guide} accept="video/*" wide onChange={(v) => d.set({ guide: v })} />
          </div>
          {d.guide && (
            <div className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>
              原视频：{guideMeta.width && guideMeta.height ? `${guideMeta.width}×${guideMeta.height} · ` : ""}
              {guideDur ? `${guideDur.toFixed(1)} 秒` : "时长未知"} · {guideMeta.has_audio ? "有音轨" : "无音轨"}
              {viggle && guideDur > VIGGLE_MAX_SECONDS && d.durationMode === "full" && `（Viggle 单次最长 ${VIGGLE_MAX_SECONDS} 秒，只取前 ${VIGGLE_MAX_SECONDS} 秒）`}
              {viggle && !guideMeta.has_audio && "（Viggle 只继承原声，成片会是静音）"}
            </div>
          )}
          <div style={{ marginTop: 12 }}>
            <button className="btn sm" disabled={extras.length >= maxExtras || extraBusy} onClick={() => extraInput.current?.click()}>
              ➕ {extraBusy ? "上传中…" : `可选：追加服装 / 道具 / 场景参考图（<Picture 2> 起，最多 ${maxExtras} 张）`}
            </button>
            <input
              ref={extraInput}
              type="file"
              accept="image/*"
              multiple
              hidden
              onChange={async (e) => {
                const files = Array.from(e.target.files ?? []).slice(0, maxExtras - extras.length);
                setExtraBusy(true);
                try {
                  const ups = [];
                  for (const f of files) ups.push(await libraryApi.upload(f));
                  d.set({ extras: [...extras, ...ups] });
                } finally {
                  setExtraBusy(false);
                  if (extraInput.current) extraInput.current.value = "";
                }
              }}
            />
            {extras.length > 0 && (
              <div className="row" style={{ gap: 8, marginTop: 8, flexWrap: "wrap" }}>
                {extras.map((x, i) => (
                  <div key={x.path} className="ref-tile">
                    <img src={mediaUrl(x.url)} alt="" />
                    <span className="tag">{`<Picture ${i + 2}>`}</span>
                    <button className="x" aria-label="移除" onClick={() => d.set({ extras: extras.filter((_, j) => j !== i) })}>
                      ×
                    </button>
                  </div>
                ))}
              </div>
            )}
            {d.extras.length > maxExtras && (
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>Viggle 最多 4 张图（角色图 + 3 张），多出的不会提交</div>
            )}
          </div>
        </Card>

        <Card step={3} title="说清楚换谁、换成谁">
          <div className="field">
            <label>原视频里要被替换的人（单人镜头可留空）</label>
            <div className="row" style={{ gap: 8 }}>
              <input
                type="text"
                style={{ flex: 1 }}
                value={d.targetDesc}
                placeholder="用显眼特征写，如：man in the white shirt and dark tie standing in the center"
                onChange={(e) => d.set({ targetDesc: e.target.value })}
              />
              <button
                className="btn sm"
                disabled={!status?.llm_enabled || !d.guide || aiTarget.isPending}
                title={status?.llm_enabled ? "用 AI 看原视频画面，识别该换掉谁" : "先在 设置 → AI 识别 填写接口"}
                onClick={() => aiTarget.mutate()}
              >
                🤖 {aiTarget.isPending ? "识别中…" : "AI 识别"}
              </button>
            </div>
          </div>
          <div className="field" style={{ marginTop: 10 }}>
            <label>新角色外观（英文更稳）</label>
            <div className="row" style={{ gap: 8 }}>
              <input
                type="text"
                style={{ flex: 1 }}
                value={d.roleDesc}
                placeholder="如：silver short-haired girl in a red techwear jacket and cargo pants"
                onChange={(e) => d.set({ roleDesc: e.target.value })}
              />
              <button
                className="btn sm"
                disabled={!status?.llm_enabled || !d.role || aiRole.isPending}
                title={status?.llm_enabled ? "用 AI 看角色图，自动描述外观与穿搭" : "先在 设置 → AI 识别 填写接口"}
                onClick={() => aiRole.mutate()}
              >
                🤖 {aiRole.isPending ? "识别中…" : "AI 识别"}
              </button>
            </div>
          </div>
          {aiNote && <div className="hint" style={{ marginTop: 8 }}>{aiNote}</div>}
          <ErrorBox error={aiRole.error || aiTarget.error} />
          <div className="seg wide" style={{ marginTop: 12 }}>
            {CHAR_TYPES.map((c) => (
              <button key={c.v} className={d.charType === c.v ? "active" : ""} onClick={() => d.set({ charType: c.v })}>
                {c.label}
              </button>
            ))}
          </div>
          <label className="row" style={{ gap: 6, marginTop: 10, fontSize: 13 }}>
            <input type="checkbox" checked={d.turnaround} onChange={(e) => d.set({ turnaround: e.target.checked })} />
            参考图是多视角三视图 / 设定图（只渲染 1 个角色）
          </label>
          <details className="adv" style={{ marginTop: 12 }}>
            <summary>📝 最终提示词（{d.manualPrompt ? "手动编辑中" : "自动同步"}）</summary>
            <div className="row" style={{ gap: 8, margin: "10px 0", flexWrap: "wrap" }}>
              {!viggle && (
                <select
                  value={d.promptStyle}
                  onChange={(e) => d.set({ promptStyle: e.target.value as "concise" | "h3_6section" })}
                  disabled={d.manualPrompt}
                >
                  <option value="concise">简洁指令（默认）</option>
                  <option value="h3_6section">H3 六段式</option>
                </select>
              )}
              {viggle && <span className="muted" style={{ fontSize: 12 }}>Viggle 固定用 H3 六段式（官方只验证过这种格式）</span>}
              <span className="spacer" />
              {d.manualPrompt ? (
                <button className="btn sm" onClick={() => d.set({ manualPrompt: false })}>🔄 恢复自动同步</button>
              ) : (
                <button className="btn sm" onClick={() => d.set({ manualPrompt: true, customPrompt: shownPrompt })}>✏️ 手动编辑</button>
              )}
            </div>
            <textarea
              className="prompt-box"
              rows={viggle ? 12 : 5}
              readOnly={!d.manualPrompt}
              value={shownPrompt}
              placeholder="填写上方描述后自动生成…"
              onChange={(e) => d.set({ customPrompt: e.target.value })}
              style={{ fontFamily: "var(--mono)", fontSize: 12 }}
            />
          </details>
        </Card>

        <Card step={4} title="时长与参数">
          <div className="seg wide">
            <button className={d.durationMode === "preview_5s" ? "active" : ""} onClick={() => d.set({ durationMode: "preview_5s" })}>
              ⚡ 先跑 5 秒试片（推荐）
            </button>
            <button className={d.durationMode === "full" ? "active" : ""} onClick={() => d.set({ durationMode: "full" })}>
              🔥 跑完整段{viggle ? `（最长 ${VIGGLE_MAX_SECONDS} 秒）` : ""}
            </button>
          </div>
          <div className="grid-2" style={{ marginTop: 12 }}>
            {d.durationMode === "preview_5s" && (
              <div className="field">
                <label>试片从第几秒开始</label>
                <input type="number" min={0} step={0.5} value={d.startSec} onChange={(e) => d.set({ startSec: Number(e.target.value) || 0 })} />
              </div>
            )}
            <div className="field">
              <label>音轨</label>
              <select value={audioMode} onChange={(e) => d.set({ audioMode: e.target.value as SwapAudio })}>
                {AUDIO.filter((a) => !viggle || a.viggle).map((a) => (
                  <option key={a.v} value={a.v}>
                    {viggle && a.v === "auto" ? "保留原视频声音（Viggle 不生成新音轨）" : a.label}
                  </option>
                ))}
              </select>
            </div>
            {viggle ? (
              <>
                <div className="field">
                  <label>画面精细度</label>
                  <select value={d.viggleMp} onChange={(e) => d.set({ viggleMp: e.target.value as "" | "0.57" })}>
                    <option value="">0.38MP 标准（预设，最快）</option>
                    <option value="0.57">0.57MP 清晰（官方示例，更慢）</option>
                  </select>
                </div>
                <div className="field">
                  <label>锁定关键帧（可选）</label>
                  <input
                    type="number"
                    min={-1}
                    value={d.pinFrame}
                    onChange={(e) => d.set({ pinFrame: Math.max(-1, Math.floor(Number(e.target.value))) })}
                  />
                  <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                    角色图是从原视频（本次片段，24 fps）第几帧改画来的就填几，会钉在那一帧；-1 = 不锁，只当外观参考
                  </div>
                </div>
              </>
            ) : (
              <>
                <div className="field">
                  <label>原脸柔化</label>
                  <select value={d.blurMode} onChange={(e) => d.set({ blurMode: e.target.value as "none" | "head_only" | "full_body" })}>
                    <option value="none">不柔化原片（推荐）</option>
                    <option value="head_only">仅头部柔化（新角色被原脸压制时再开）</option>
                    <option value="full_body">全身柔化（会连带糊掉周围人物，慎用）</option>
                  </select>
                </div>
                <div className="field">
                  <label>原视频送入精细度</label>
                  <select value={d.guideMp} onChange={(e) => d.set({ guideMp: e.target.value })}>
                    <option value="auto">自动（卡通 / Q 版 0.46MP，其余 0.23MP）</option>
                    <option value="0.46">0.46MP 精细（比例更贴近参考图，约慢 40%）</option>
                    <option value="0.23">0.23MP 标准（最快）</option>
                  </select>
                </div>
              </>
            )}
            <div className="field">
              <label>输出尺寸</label>
              <select value={d.size} onChange={(e) => d.set({ size: e.target.value })}>
                {SIZES.map((s) => (
                  <option key={s.v} value={s.v}>
                    {viggle && s.v === "auto" ? "自动（按上面的精细度）" : s.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <label className="row" style={{ gap: 6, marginTop: 10, fontSize: 13 }}>
            <input type="checkbox" checked={d.keepBg} onChange={(e) => d.set({ keepBg: e.target.checked })} />
            保留原视频背景与光影
          </label>
          <details className="adv" style={{ marginTop: 10 }}>
            <summary>⚙️ 高级（主模型 / 方案 / 步数 / 种子 / 附加参数）</summary>
            <div className="field" style={{ marginTop: 10 }}>
              <label>{viggle ? "Viggle 换人模型" : "换人主模型"}</label>
              <select value={d.checkpoint} onChange={(e) => d.set({ checkpoint: e.target.value })}>
                <option value="auto">🤖 自动（{viggle ? "显存 ≥ 24 GB 用 INT8，否则 INT4" : "按显存选 Ref2VA 模型"}）</option>
                {(viggle ? viggleModels : ref2vaModels).map((m) => (
                  <option key={m.filename} value={m.filename}>
                    {m.filename}
                    {m.precision ? ` (${String(m.precision).toUpperCase()})` : ""}
                  </option>
                ))}
              </select>
            </div>
            {!viggle && (
              <div className="grid-2" style={{ marginTop: 10 }}>
                <div className="field">
                  <label>方案（工作流预设）</label>
                  <select value={d.workflow} onChange={(e) => d.set({ workflow: e.target.value })}>
                    <option value="">自动（默认）</option>
                    {swapWorkflows.map(([k, x]) => (
                      <option key={k} value={k}>
                        {x.label || k}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label>采样步数（0 = 自动）</label>
                  <input type="number" min={0} max={50} value={d.steps} onChange={(e) => d.set({ steps: Number(e.target.value) || 0 })} />
                </div>
              </div>
            )}
            <div className="grid-2" style={{ marginTop: 10 }}>
              <div className="field">
                <label>随机种子</label>
                <input type="number" value={d.seed} onChange={(e) => d.set({ seed: Number(e.target.value) })} />
              </div>
              <div className="field">
                <label>附加 CLI 参数（可选）</label>
                <input type="text" value={d.extraArgs} placeholder={viggle ? "如 --vram-budget 12gb" : "如 --shift 6/3"} onChange={(e) => d.set({ extraArgs: e.target.value })} />
              </div>
            </div>
            {!viggle && (
              <label className="row" style={{ gap: 6, marginTop: 10, fontSize: 13 }} title="需要带 codec_gazer 编译的 tela">
                <input type="checkbox" checked={d.codecopsd} onChange={(e) => d.set({ codecopsd: e.target.checked })} />
                CodecOPSD 加速（需含 codec_gazer 的 tela）
              </label>
            )}
            {viggle && (
              <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                Viggle Remake 固定 euler · cfg 1.0 · 6 步官方 knots，不叠加 LoRA；tela {caps?.version || "未知版本"}
              </div>
            )}
          </details>
          <div style={{ marginTop: 14 }}>
            <button className="btn primary block" disabled={!canSubmit} onClick={() => submit.mutate()} title={missing}>
              🎭 {task?.running ? "已有任务在执行…" : submit.isPending ? "提交中…" : missing || (viggle ? "开始 Viggle 换人" : "开始换人")}
            </button>
          </div>
          <div style={{ marginTop: 10 }}>
            <ErrorBox error={submit.error} />
          </div>
        </Card>
      </div>
      <div>
        <LivePanel kind="swap" />
        {result?.orig_url && (
          <Card title="原片对比（同一片段、同帧率）">
            <video src={mediaUrl(result.orig_url)} controls style={{ width: "100%", borderRadius: 8 }} />
          </Card>
        )}
        <div style={{ marginTop: 16 }}>
          <RecentWorks />
        </div>
      </div>
    </div>
  );
}
