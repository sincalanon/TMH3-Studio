/**
 * 视频生成（迁移自旧版 #panel-video），提交 /api/generate/video，字段与旧版一致，另加 ref_items_mp。
 * 子模式：标准（文生 / 单图驱动）· 多参 Ref2VA（图片 + 多段参考视频 + 音频）· 首尾帧 FL2VA
 * · 视频续写（tela ≥ 0.5.21 的 --extend：接着已有视频的结尾往下拍，低版本按钮灰掉）。
 * 画幅 8 种、分辨率 360p–1080p、时长 3–20 秒、音轨四种模式；服务端负责 H3 六段整理与字幕防烧录。
 */
import { useMutation } from "@tanstack/react-query";
import { useRef } from "react";
import { llmApi, taskApi } from "@/api/endpoints";
import { LivePanel } from "@/components/LivePanel";
import { RecentWorks } from "@/components/RecentWorks";
import { Card } from "@/components/ui/Card";
import { ErrorBox } from "@/components/ui/ErrorBox";
import { SlotUpload } from "@/components/ui/SlotUpload";
import {
  useEngineCaps, useHardware,
  useStatus,
  useTask,
  useWorkflows,
} from "@/hooks/queries";
import {
  type AudioMode,
  refTags,
  type VideoSubmode,
  useVideoDraft,
  videoSize,
} from "@/stores/videoDraft";
import { ExtendSource } from "./ExtendSource";
import { RefTray } from "./RefTray";

const SUBMODES: { v: VideoSubmode; label: string; desc: string }[] = [
  {
    v: "standard",
    label: "文生 / 单图",
    desc: "纯文字生成，或上传 1 张图让它动起来",
  },
  {
    v: "multiref",
    label: "多参 Ref2VA",
    desc: "多张图 + 多段参考视频 + 音频自由组合",
  },
  {
    v: "fl2va",
    label: "首尾帧 FL2VA",
    desc: "给定开头 / 结尾画面，生成中间过渡",
  },
  {
    v: "extend",
    label: "视频续写",
    desc: "接着一段已有视频的结尾往下拍，画面和声音无缝衔接；画幅、分辨率沿用原视频",
  },
];
const EXTEND_MIN_TELA = "0.5.21";
const EXTEND_ANCHORS: { v: number; label: string }[] = [
  { v: 0, label: "1.6 秒（39 帧，默认）" },
  { v: 90, label: "3.8 秒（90 帧）" },
  { v: 141, label: "5.9 秒（141 帧）" },
];
const RATIOS: { v: string; w: number; h: number }[] = [
  { v: "16:9", w: 34, h: 19 },
  { v: "1:1", w: 26, h: 26 },
  { v: "3:4", w: 21, h: 28 },
  { v: "4:3", w: 28, h: 21 },
  { v: "9:16", w: 19, h: 34 },
  { v: "2:3", w: 21, h: 32 },
  { v: "3:2", w: 32, h: 21 },
  { v: "21:9", w: 38, h: 16 },
];
const RESOLUTIONS = [360, 480, 720, 840, 960, 1080];
const ANYFLOW2_FILES = {
  ref2va: "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
  t2va: "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
} as const;

const AUDIO_MODES: { v: AudioMode; label: string }[] = [
  { v: "generate", label: "AI 同步生成 32kHz 立体声" },
  { v: "forced", label: "继承参考视频原声（多参含视频时）" },
  { v: "custom_file", label: "上传外部音频驱动" },
  { v: "none", label: "静音输出" },
];
const CHIPS: { name: string; mode: VideoSubmode; text: string }[] = [
  {
    name: "💃 照着视频跳舞",
    mode: "multiref",
    text: "<Picture 1> performs the exact dance choreography of <Video 1>, matching its rhythm and body motion, while the camera movement follows <Video 2>. Natural lighting, live-action.",
  },
  {
    name: "👗 换装复刻动作",
    mode: "multiref",
    text: "The character from <Picture 1> wearing the outfit from <Picture 2> fully recreates the camera motion and action timing of <Video 1>, natural detailed lighting.",
  },
  {
    name: "🗡 风雪剑客分镜",
    mode: "standard",
    text: "Aerial wide shot: a swordsman in white stands alone on a snowy mountain peak, cloak flapping, howling wind || Sudden cut to an extreme close-up of his eyes snapping open as he draws his sword, crisp metallic ring.",
  },
  {
    name: "🎞 接着往下演",
    mode: "extend",
    text: "Continuing the same shot without a cut, she turns toward the window as the rain clears; the camera slowly pushes in, footsteps fade down the corridor.",
  },
];

export function VideoPage() {
  const d = useVideoDraft();
  const { data: wf } = useWorkflows();
  const { data: status } = useStatus();
  const { data: task } = useTask();
  const { data: caps } = useEngineCaps();
  const { data: hw } = useHardware();
  const promptRef = useRef<HTMLTextAreaElement>(null);
  // 旧会话的草稿里没有 extend 这一格，取不到时按空串处理
  const prompt = d.prompts[d.submode] ?? "";
  const isExtend = d.submode === "extend";
  const extendSupported = caps?.extend ?? false;
  const { w, h, size } = videoSize(d.ratio, d.res);

  const videoWorkflows = Object.entries(wf?.workflows ?? {}).filter(
    ([, x]) =>
      x.kind === "video" &&
      ((x.defaults?.video_submode as string | undefined) ?? "standard") ===
        d.submode,
  );
  const nVideoRefs = d.refs.filter((r) => r.media_type === "video").length;
  const dits = (status?.models?.available_dit ?? []).filter(
    (m) => m.role !== "image",
  );
  // AnyFlow 2.0：纯文生 / 首尾帧用 t2va LoRA，单图驱动 / 多参用 ref2va LoRA（与后端 engine/accel.py 一致）
  const isPureT2v = d.submode === "standard" && !d.refImage;
  const anyflowFile =
    d.submode === "fl2va" || isPureT2v
      ? ANYFLOW2_FILES.t2va
      : ANYFLOW2_FILES.ref2va;
  const anyflowInstalled = (status?.models?.available_loras ?? []).some(
    (m) => m.filename === anyflowFile,
  );
  const anyflowSupported = caps?.anyflow2 ?? false;
  const accel = anyflowSupported ? (d.accel ?? "auto") : "auto";
  // RelayVSR 超分：2× 需 tela ≥ 0.5.19，4× 需 ≥ 0.5.20；DiT + Flash VAE 都下载了才算装齐
  const upInstalled = status?.models?.available_upscales ?? [];
  const upSupported = {
    x2: caps?.upscaler ?? false,
    x4: caps?.upscaler_x4 ?? false,
  };
  const rawUp = d.upscale ?? "off";
  // 续写要和原视频拼接，同尺寸才拼得上，所以续写时不超分（后端同样忽略）
  const upscale =
    !isExtend && rawUp !== "off" && upSupported[rawUp] ? rawUp : "off";
  // 续写的声音接着原视频由 AI 生成：只有「生成 / 静音」两种
  const audioMode: AudioMode =
    isExtend && d.audioMode !== "none" ? "generate" : d.audioMode;
  const audioModes = isExtend
    ? AUDIO_MODES.filter((a) => a.v === "generate" || a.v === "none")
    : AUDIO_MODES;
  const upFactor = upscale === "x4" ? 4 : upscale === "x2" ? 2 : 1;

  function insertTag(tag: string) {
    const el = promptRef.current;
    const pos = el?.selectionStart ?? prompt.length;
    const before = prompt.slice(0, pos);
    const sep = before && !before.endsWith(" ") ? " " : "";
    d.setPrompt(`${before}${sep}${tag} ${prompt.slice(pos)}`);
  }

  const submit = useMutation({
    mutationFn: () => {
      const multi = d.submode === "multiref";
      return taskApi.generateVideo({
        prompt: prompt.trim(),
        workflow: d.workflow,
        checkpoint: d.checkpoint || "auto",
        video_submode: d.submode,
        ref_image: d.submode === "standard" ? (d.refImage?.path ?? "") : "",
        ref_items: multi ? d.refs.map((r) => r.path) : [],
        ref_items_mp: multi ? d.refs.map((r) => r.mp) : [],
        first_frame: d.submode === "fl2va" ? (d.first?.path ?? "") : "",
        last_frame: d.submode === "fl2va" ? (d.last?.path ?? "") : "",
        audio_file:
          audioMode === "custom_file" ? (d.audioFile?.path ?? "") : "",
        size,
        seconds: d.seconds,
        steps: d.steps,
        accel,
        upscale,
        audio_mode: audioMode,
        seed: d.seed,
        extra_args: d.extraArgs,
        ...(isExtend
          ? {
              extend_video: d.extendSrc?.path ?? "",
              extend_anchor_frames: d.extendAnchor ?? 0,
              extend_keep_audio: d.extendKeepAudio ?? true,
              extend_join: d.extendJoin ?? true,
            }
          : {}),
      });
    },
  });

  // 有图：AI 看图写提示词；没图：按草稿扩写（与旧版 aiAssistPrompt / polishPrompt 一致）
  const aiWrite = useMutation({
    mutationFn: async () => {
      const apiMode =
        d.submode === "multiref"
          ? "video_multiref"
          : d.submode === "fl2va"
            ? "video_fl2va"
            : "video_standard"; // 续写同文生
      let images: string[] = [];
      let others: string[] = [];
      let frameRole = "";
      if (d.submode === "multiref") {
        const tags = refTags(d.refs);
        images = d.refs
          .filter((r) => r.media_type === "image")
          .map((r) => r.path);
        others = tags.filter((t) => !t.startsWith("<Picture"));
      } else if (d.submode === "fl2va") {
        images = [d.first?.path, d.last?.path].filter(Boolean) as string[];
        if (images.length === 1) frameRole = d.first ? "first" : "last";
      } else if (d.refImage) {
        images = [d.refImage.path];
      }
      if (images.length) {
        return llmApi.writePrompt({
          mode: apiMode,
          images,
          other_refs: others,
          frame_role: frameRole,
          user_text: prompt,
        });
      }
      if (!prompt.trim())
        throw new Error("请先写一句简要想法，或上传参考图，再让 AI 写提示词");
      return llmApi.polish({
        mode:
          d.submode === "multiref"
            ? "video_multiref"
            : d.submode === "fl2va"
              ? "video_fl2va"
              : "video_base",
        raw_text: prompt,
        has_ref_image: d.refs.length > 0,
      });
    },
    onSuccess: (r) => r.prompt && d.setPrompt(r.prompt),
  });

  const missing =
    isExtend && !extendSupported
      ? `视频续写需要 tela ≥ ${EXTEND_MIN_TELA}`
      : isExtend && !d.extendSrc
        ? "请选择要续写的原视频"
        : !prompt.trim()
          ? "请填写视频描述"
          : d.submode === "multiref" && !d.refs.length
            ? "多参模式请至少添加 1 个参考素材"
            : d.submode === "fl2va" && !d.first && !d.last
              ? "首尾帧模式请上传首帧或尾帧"
              : audioMode === "custom_file" && !d.audioFile
                ? "请选择外部音频文件"
                : accel === "anyflow2" && !anyflowInstalled
                  ? "AnyFlow 加速需先在模型管家下载对应 LoRA"
                  : upscale !== "off" && !upInstalled.includes(upscale)
                    ? `超分 ${upFactor}× 需先在模型管家下载 RelayVSR ${upFactor}× 两项`
                    : "";
  const canSubmit = !missing && !submit.isPending && !task?.running;

  return (
    <div className="gen-layout">
      <div>
        <Card step={1} title="选择生成方式">
          <div className="seg wide">
            {SUBMODES.map((m) => (
              <button
                key={m.v}
                className={d.submode === m.v ? "active" : ""}
                disabled={m.v === "extend" && !extendSupported}
                title={
                  m.v === "extend" && !extendSupported
                    ? `需要 tela ≥ ${EXTEND_MIN_TELA}，当前 ${caps?.version || "未知版本"}`
                    : ""
                }
                onClick={() => d.set({ submode: m.v, workflow: "" })}
              >
                {m.label}
              </button>
            ))}
          </div>
          <div className="muted" style={{ fontSize: 12.5, marginTop: 8 }}>
            {SUBMODES.find((m) => m.v === d.submode)?.desc}
          </div>
          {!extendSupported && (
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              「视频续写」需要 tela ≥ {EXTEND_MIN_TELA}（当前{" "}
              {caps?.version || "未知版本"}），可在 设置 → 版本 升级后使用
            </div>
          )}

          <div style={{ marginTop: 12 }}>
            {d.submode === "standard" && (
              <SlotUpload
                label="可选：驱动图（<Picture 1>）"
                value={d.refImage}
                accept="image/*"
                onChange={(v) => d.set({ refImage: v })}
              />
            )}
            {d.submode === "fl2va" && (
              <div
                className="row"
                style={{ gap: 16, alignItems: "flex-start" }}
              >
                <SlotUpload
                  label="起始首帧图"
                  value={d.first}
                  accept="image/*"
                  onChange={(v) => d.set({ first: v })}
                />
                <SlotUpload
                  label="结束尾帧图"
                  value={d.last}
                  accept="image/*"
                  onChange={(v) => d.set({ last: v })}
                />
              </div>
            )}
            {d.submode === "multiref" && (
              <RefTray caps={caps} onInsert={insertTag} />
            )}
            {isExtend && (
              <>
                <ExtendSource
                  value={d.extendSrc}
                  onChange={(v) => d.set({ extendSrc: v })}
                />
                <div className="grid-2" style={{ marginTop: 10 }}>
                  <div className="field">
                    <label>衔接长度（取原视频结尾，原样保留）</label>
                    <select
                      value={d.extendAnchor ?? 0}
                      onChange={(e) =>
                        d.set({ extendAnchor: Number(e.target.value) })
                      }
                    >
                      {EXTEND_ANCHORS.map((a) => (
                        <option key={a.v} value={a.v}>
                          {a.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="field">
                    <label>选项</label>
                    <label className="row" style={{ gap: 6, fontSize: 13 }}>
                      <input
                        type="checkbox"
                        checked={d.extendKeepAudio ?? true}
                        onChange={(e) =>
                          d.set({ extendKeepAudio: e.target.checked })
                        }
                      />
                      衔接处同时接上原视频的声音
                    </label>
                    <label className="row" style={{ gap: 6, fontSize: 13 }}>
                      <input
                        type="checkbox"
                        checked={d.extendJoin ?? true}
                        onChange={(e) =>
                          d.set({ extendJoin: e.target.checked })
                        }
                      />
                      生成后拼成「原视频 + 续写」完整版
                    </label>
                  </div>
                </div>
                <div className="muted" style={{ fontSize: 12, marginTop: 6 }}>
                  衔接段越长，动作和声音越连贯，但新内容占比越小；原视频没有声音时只衔接画面。
                </div>
              </>
            )}
          </div>
          {isExtend && caps?.oneshot_text_resident && (
            <div className="hint warn" style={{ marginTop: 10 }}>
              ⚠ tela {caps.version} 单次出片会把约 15 GB
              文本编码器一直留在内存（官方问题 #385），32 GB
              及以下内存的电脑可能明显变慢；升级到 {caps.recommended} 即可修复。
            </div>
          )}
          {d.submode === "multiref" && caps && caps.notes.length > 0 && (
            <div className="hint warn" style={{ marginTop: 10 }}>
              {caps.notes.map((n) => (
                <div key={n}>⚠ {n}</div>
              ))}
            </div>
          )}
        </Card>

        <Card
          step={2}
          title="写动作、关系与声音 / 台词"
          extra={
            <button
              className="btn sm"
              disabled={!status?.llm_enabled || aiWrite.isPending}
              title={
                status?.llm_enabled
                  ? "有参考图时看图写完整提示词；没有时扩写草稿"
                  : "先在 设置 → AI 识别 填写接口"
              }
              onClick={() => aiWrite.mutate()}
            >
              🤖 {aiWrite.isPending ? "AI 写作中…" : "AI 写提示词"}
            </button>
          }
        >
          <div className="hint" style={{ marginBottom: 10 }}>
            💡 正文请用英文（中文会被 H3
            烧成画面字幕，提交时会被拦截）；台词原文写在 &lt;d&gt;[Chinese]
            …&lt;/d&gt; 里；用 || 切分镜。有参考素材时服务端会自动整理成 H3
            六段结构。
          </div>
          <textarea
            ref={promptRef}
            className="prompt-box"
            value={prompt}
            placeholder={
              d.submode === "multiref"
                ? "说明每个素材的角色，例如：<Picture 1> performs the dance from <Video 1>, camera follows <Video 2> …"
                : "例如：Medium shot, a girl in a white coat walks through snowy Tokyo streets at dusk, warm light …"
            }
            onChange={(e) => d.setPrompt(e.target.value)}
          />
          <div className="row" style={{ marginTop: 10, flexWrap: "wrap" }}>
            {CHIPS.filter(
              (c) =>
                c.mode === d.submode ||
                (d.submode === "fl2va" && c.mode !== "extend"),
            ).map((c) => (
              <button
                key={c.name}
                className="btn sm"
                onClick={() => d.setPrompt(c.text)}
              >
                {c.name}
              </button>
            ))}
            <button
              className="btn sm"
              onClick={() =>
                d.setPrompt(prompt ? `${prompt.trimEnd()} || ` : "")
              }
            >
              ➕ 切分镜 ||
            </button>
          </div>
          <ErrorBox error={aiWrite.error} />
        </Card>

        <Card step={3} title={isExtend ? "续写时长" : "画幅、分辨率与时长"}>
          {!isExtend && (
            <>
              <div className="aspect-grid">
                {RATIOS.map((a) => (
                  <button
                    key={a.v}
                    className={`aspect-opt ${d.ratio === a.v ? "active" : ""}`}
                    onClick={() => d.set({ ratio: a.v })}
                  >
                    <span
                      className="aspect-shape"
                      style={{ width: a.w, height: a.h }}
                    />
                    {a.v}
                  </button>
                ))}
              </div>
              <div className="seg" style={{ marginTop: 12 }}>
                {RESOLUTIONS.map((r) => (
                  <button
                    key={r}
                    className={d.res === r ? "active" : ""}
                    onClick={() => d.set({ res: r })}
                  >
                    {r}p
                  </button>
                ))}
              </div>
            </>
          )}
          <div className="row" style={{ marginTop: 12 }}>
            <input
              type="range"
              min={3}
              max={20}
              value={d.seconds}
              onChange={(e) => d.set({ seconds: Number(e.target.value) })}
              style={{ flex: 1 }}
              aria-label="时长"
            />
            <b style={{ minWidth: 48, textAlign: "right" }}>
              {isExtend ? `+${d.seconds}` : d.seconds} 秒
            </b>
          </div>
          <div className="muted" style={{ fontSize: 12.5, marginTop: 6 }}>
            {isExtend
              ? `在原视频后面新增约 ${d.seconds} 秒；画幅和分辨率沿用原视频（不重新缩放，衔接处不会变糊）`
              : `当前：${d.ratio} · ${d.res}p · ${w}×${h} · ${d.seconds} 秒`}
          </div>
          {hw && hw.vram_tier !== "unknown" && hw.vram_tier !== ">16G" && (
            (!isExtend && d.res > hw.video_max_res) || d.seconds > hw.video_max_seconds || d.upscale !== "off") && (
            <div className="hint warn" style={{ marginTop: 8 }}>
              ⚠ {hw.vram_tier} 显卡建议 ≤ {hw.video_max_res}p、≤ {hw.video_max_seconds} 秒、不开超分；超出也能出片，但会更慢，显存紧时可能失败。
            </div>
          )}
        </Card>

        <Card>
          <div className="grid-2">
            <div className="field">
              <label>音轨</label>
              <select
                value={audioMode}
                onChange={(e) =>
                  d.set({ audioMode: e.target.value as AudioMode })
                }
              >
                {audioModes.map((a) => (
                  <option key={a.v} value={a.v}>
                    {a.label}
                  </option>
                ))}
              </select>
              {audioMode === "forced" &&
                d.submode === "multiref" &&
                nVideoRefs === 0 && (
                  <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                    没有参考视频时会自动改为 AI 生成音轨
                  </div>
                )}
            </div>
            <div className="field">
              <label>方案（留空 = 自动匹配模型）</label>
              <select
                value={d.workflow}
                onChange={(e) => d.set({ workflow: e.target.value })}
              >
                <option value="">自动推荐（默认）</option>
                {videoWorkflows.map(([k, x]) => (
                  <option key={k} value={k}>
                    {x.label || k}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="field" style={{ marginTop: 10 }}>
            <label>采样加速</label>
            <div className="seg wide">
              <button
                className={accel === "auto" ? "active" : ""}
                onClick={() => d.set({ accel: "auto" })}
              >
                默认（按 LoRA 自动）
              </button>
              <button
                className={accel === "anyflow2" ? "active" : ""}
                disabled={!anyflowSupported}
                title={
                  anyflowSupported
                    ? ""
                    : `需要 tela ≥ 0.5.6，推荐 ${caps?.recommended ?? "0.5.22"}`
                }
                onClick={() => d.set({ accel: "anyflow2" })}
              >
                ⚡ AnyFlow 2.0 四步
              </button>
            </div>
            <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              {!anyflowSupported
                ? `当前 tela ${caps?.version || "未知版本"} 不支持，需 ≥ 0.5.6（推荐 ${caps?.recommended ?? "0.5.22"}）`
                : accel === "anyflow2"
                  ? anyflowInstalled
                    ? `NVIDIA AnyFlow 2.0：euler · cfg 1.0 · 默认 4 步（高级里可改 6 / 8 步），会替换方案里的加速 LoRA`
                    : `未找到 ${anyflowFile}，请在『模型管家』下载「AnyFlow 2.0 四步加速 LoRA」（约 2.8 GB）`
                  : "可选：NVIDIA AnyFlow 2.0 四步蒸馏，步数更少、出片更快"}
            </div>
          </div>
          {!isExtend && (
            <div className="field" style={{ marginTop: 10 }}>
              <label>超分（生成后放大，RelayVSR）</label>
              <div className="seg wide">
                <button
                  className={upscale === "off" ? "active" : ""}
                  onClick={() => d.set({ upscale: "off" })}
                >
                  关闭
                </button>
                {(["x2", "x4"] as const).map((s) => (
                  <button
                    key={s}
                    className={upscale === s ? "active" : ""}
                    disabled={!upSupported[s]}
                    title={
                      upSupported[s]
                        ? ""
                        : `需要 tela ≥ ${s === "x2" ? "0.5.19" : "0.5.20"}，推荐 ${caps?.recommended ?? "0.5.22"}`
                    }
                    onClick={() => d.set({ upscale: s })}
                  >
                    🔍 {s === "x2" ? "2×" : "4×"}
                  </button>
                ))}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                {!upSupported.x2
                  ? `当前 tela ${caps?.version || "未知版本"} 不支持，2× 需 ≥ 0.5.19、4× 需 ≥ 0.5.20（推荐 ${caps?.recommended ?? "0.5.22"}）`
                  : upscale === "off"
                    ? "可选：出片后再用 RelayVSR 放大画面，保留原帧率和音轨"
                    : upInstalled.includes(upscale)
                      ? `输出约 ${w * upFactor}×${h * upFactor}${upscale === "x4" ? "，文件和耗时都会明显增加，显存小的卡建议先试 2×" : ""}`
                      : `请在『模型管家』下载「RelayVSR ${upFactor}× 超分模型」和「RelayVSR ${upFactor}× Flash VAE」（约 5.3 GB）`}
              </div>
            </div>
          )}
          {audioMode === "custom_file" && (
            <div style={{ marginTop: 10 }}>
              <SlotUpload
                label="外部配音 / 音乐（.mp3 / .wav / .m4a）"
                value={d.audioFile}
                accept="audio/*"
                onChange={(v) => d.set({ audioFile: v })}
              />
            </div>
          )}
          <details className="adv" style={{ marginTop: 10 }}>
            <summary>⚙️ 高级微调（步数 / 种子 / 附加参数）</summary>
            <div className="grid-2" style={{ marginTop: 10 }}>
              <div className="field">
                <label>
                  {accel === "anyflow2"
                    ? "采样步数（AnyFlow：0 = 4 步，可选 6 / 8）"
                    : "采样步数（0 = 自动）"}
                </label>
                <input
                  type="number"
                  min={0}
                  max={50}
                  value={d.steps}
                  onChange={(e) =>
                    d.set({ steps: Number(e.target.value) || 0 })
                  }
                />
              </div>
              <div className="field">
                <label>随机种子（-1 = 随机）</label>
                <input
                  type="number"
                  value={d.seed}
                  onChange={(e) => d.set({ seed: Number(e.target.value) })}
                />
              </div>
            </div>
            <div className="field" style={{ marginTop: 10 }}>
              <label>视频主模型</label>
              <select
                value={d.checkpoint}
                onChange={(e) => d.set({ checkpoint: e.target.value })}
              >
                <option value="auto">
                  🤖 按当前玩法自动选最佳模型（默认）
                </option>
                {dits.map((m) => (
                  <option key={m.filename} value={m.filename}>
                    {m.filename}
                    {m.precision
                      ? ` (${String(m.precision).toUpperCase()})`
                      : ""}
                  </option>
                ))}
              </select>
            </div>
            <div className="field" style={{ marginTop: 10 }}>
              <label>附加 CLI 参数（可选）</label>
              <input
                type="text"
                value={d.extraArgs}
                placeholder="如 --spark on"
                onChange={(e) => d.set({ extraArgs: e.target.value })}
              />
            </div>
            {caps && (
              <div className="muted" style={{ fontSize: 12, marginTop: 8 }}>
                引擎：tela {caps.version || "未知版本"}
                {caps.abi ? ` · ABI v${caps.abi}` : ""} · 参考视频上限{" "}
                {caps.max_ref_videos} 段 · 推荐 {caps.recommended}
                {caps.upgrade_recommended && (
                  <div className="hint warn" style={{ marginTop: 6 }}>
                    ⚠ 建议升级到 tela {caps.recommended}
                    {caps.text_spill_regression
                      ? "：修复 32GB 内存电脑每次出片多等 20–30 秒加载"
                      : caps.win_acp_1113
                        ? "：修复中文 Windows 上的 1113 报错，并支持 4× 超分"
                        : ""}
                  </div>
                )}
              </div>
            )}
          </details>
          <div style={{ marginTop: 14 }}>
            <button
              className="btn primary block"
              disabled={!canSubmit}
              onClick={() => submit.mutate()}
              title={missing}
            >
              🎬{" "}
              {task?.running
                ? "已有任务在执行…"
                : submit.isPending
                  ? "提交中…"
                  : missing || (isExtend ? "开始续写" : "生成有声视频")}
            </button>
          </div>
          <div style={{ marginTop: 10 }}>
            <ErrorBox error={submit.error} />
          </div>
        </Card>
      </div>
      <div>
        <LivePanel kind="video" />
        <div style={{ marginTop: 16 }}>
          <RecentWorks />
        </div>
      </div>
    </div>
  );
}
