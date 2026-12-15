# -*- coding: utf-8 -*-
"""engine.extend — 视频页「视频续写」（tela ≥ 0.5.21 的 `--extend`）。

对照 tela v0.5.21（PR #327 / #369，docs/cli.md §9b、skills/tela/tasks/minimax-h3/long-video.md）：
- `--extend <clip>[:<frames>][:at=<idx>][:no-audio][:soft]`：默认把 clip 的画面 + 声音用 mask-bridge
  锁在输出第 0 帧起，再生成剩下的帧，衔接处无缝；`--frames` 是含锁定段在内的**总帧数**。
- 锁定段长度必须落在 `5+17k` 帧上；带声音时还要落在 `39+51k`（39 / 90 / 141 …）。不满足时 tela 直接报错，
  提示改用 `:soft`。所以我们自己从原视频**末尾**截出合规长度的一段（24 fps）交给 tela。
- 不给 `--size/--megapixels` 时 tela 沿用 clip 自身尺寸（32 像素对齐），锁定段不会被重采样变糊
  （#368 实测显式改尺寸会让锁定段 PSNR 掉约 5 dB），所以续写**不传 --size**。
- 不能与 `--dub` 同用；`--audio forced` 与锁定声音冲突（tela 拒绝），续写只用 generate / none。

编排（不改推理）：
1. FFmpeg 把原视频末尾 N 帧（默认 39 帧 ≈ 1.6 秒）重编码成 24 fps 的衔接段；
2. `tela render --extend 衔接段:N --frames N+新增 …`：输出 = 衔接段（锁定） + 新内容；
3. 可选：FFmpeg 把「原视频去掉末尾 N 帧」与 tela 输出拼成完整版（失败则只给续写段，不影响出片）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tmh3_studio.core.paths import OUTPUT_DIR
from tmh3_studio.engine.version import EXTEND_MIN_TELA, RECOMMENDED_TELA, TelaCapabilities

FPS = 24
DEFAULT_ANCHOR = 39  # 39 = 5+17·2 = 39+51·0：同时满足纯画面与带声音两种锁定网格，约 1.6 秒
MAX_TOTAL_FRAMES = 651  # tela Spark 单次上限（long-video.md：651 f / 27.1 s）
MIN_NEW_FRAMES = 51  # 至少新增约 2 秒
_LIBRARY_FOLDERS = ("videos", "swaps", "uploads")
_VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi")


def resolve_extend_source(raw: str) -> str:
    """把作品库 URL（/outputs/videos/x.mp4）换成本地绝对路径；本地路径原样返回。非法路径抛 ValueError。"""
    s = (raw or "").strip().split("?", 1)[0].split("#", 1)[0]
    if not s.startswith("/outputs/"):
        return s
    parts = s[len("/outputs/"):].split("/")
    if len(parts) != 2 or parts[0] not in _LIBRARY_FOLDERS:
        raise ValueError("续写原视频只能从作品库的视频 / 换人作品或上传文件里选")
    name = parts[1]
    if not name or Path(name).name != name or ".." in name:
        raise ValueError("续写原视频文件名无效")
    return str(OUTPUT_DIR / parts[0] / name)


def is_valid_anchor(n: int, with_audio: bool) -> bool:
    if with_audio:
        return n >= 39 and (n - 39) % 51 == 0
    return n >= 5 and (n - 5) % 17 == 0


def snap_anchor(requested: int, with_audio: bool, src_frames: int) -> int:
    """取 ≤ min(请求值, 原视频帧数) 的最大合规长度；请求 0 = 默认 39 帧。原视频太短返回 0。"""
    want = requested if requested and requested > 0 else DEFAULT_ANCHOR
    cap = min(want, src_frames) if src_frames > 0 else want
    step, base = (51, 39) if with_audio else (17, 5)
    if cap < base:
        return 0
    return base + ((cap - base) // step) * step


def total_frames(anchor: int, seconds: float) -> int:
    """总帧数 = 衔接段 + 新增；新增按 17 帧对齐（衔接段本身是 5+17k，总数也落在 5+17k 上）。"""
    new = max(MIN_NEW_FRAMES, int(round(float(seconds) * FPS / 17.0)) * 17)
    total = anchor + new
    if total > MAX_TOTAL_FRAMES:
        total = anchor + ((MAX_TOTAL_FRAMES - anchor) // 17) * 17
    return total


@dataclass
class ExtendPlan:
    source: Path
    anchor: int
    with_audio: bool
    total: int
    src_duration: float
    head_seconds: float  # 原视频保留的前段时长（= 截出衔接段的起点）
    warnings: list[str] = field(default_factory=list)

    @property
    def new_frames(self) -> int:
        return self.total - self.anchor

    @property
    def new_seconds(self) -> float:
        return round(self.new_frames / FPS, 2)

    def extend_spec(self, clip: Path) -> str:
        return f"{clip}:{self.anchor}" + ("" if self.with_audio else ":no-audio")


def plan_extend(source: str, meta: dict, *, seconds: float, anchor_frames: int, keep_audio: bool,
                audio_mode: str, caps: TelaCapabilities) -> ExtendPlan:
    if not caps.extend:
        raise RuntimeError(
            f"视频续写需要 tela ≥ {EXTEND_MIN_TELA}，当前为 {caps.version or '未知版本'}；"
            f"请在『设置 → 版本』升级 tela 后再用（推荐版本 {RECOMMENDED_TELA} 不含此功能）。"
        )
    src = Path(source)
    if not source or not src.is_file():
        raise RuntimeError("请先选择或上传要续写的原视频")
    if src.suffix.lower() not in _VIDEO_EXTS:
        raise RuntimeError("续写原视频需为 mp4 / mov / mkv / webm / avi")
    duration = float(meta.get("duration") or 0.0)
    if duration <= 0:
        raise RuntimeError("读不到原视频时长（FFprobe 失败或文件损坏），无法续写")
    warnings: list[str] = []
    with_audio = bool(keep_audio) and audio_mode != "none"
    if with_audio and not meta.get("has_audio"):
        with_audio = False
        warnings.append("原视频没有音轨：衔接段只锁画面，新内容的声音由 AI 生成")
    src_frames = int(duration * FPS + 1e-6)
    anchor = snap_anchor(anchor_frames, with_audio, src_frames)
    if anchor == 0:
        raise RuntimeError(f"原视频太短（{duration:.2f} 秒），至少需要 {39 / FPS:.1f} 秒才能续写")
    if anchor_frames and anchor != anchor_frames:
        warnings.append(f"衔接段 {anchor_frames} 帧不在 tela 要求的网格上，已改为 {anchor} 帧"
                        + ("（带声音时须为 39 / 90 / 141 …）" if with_audio else "（须为 5+17k）"))
    total = total_frames(anchor, seconds)
    head = max(0.0, duration - anchor / FPS)
    return ExtendPlan(src, anchor, with_audio, total, duration, round(head, 3), warnings)


def tail_cmd(ffmpeg: str, plan: ExtendPlan, out: Path) -> list[str]:
    """截原视频末尾 anchor 帧，统一成 24 fps / yuv420p（声音 48 kHz 立体声），作为 --extend 的衔接段。"""
    dur = plan.anchor / FPS
    cmd = [ffmpeg, "-y", "-ss", f"{plan.head_seconds:.3f}", "-i", str(plan.source),
           "-vf", f"fps={FPS},setsar=1,format=yuv420p", "-frames:v", str(plan.anchor),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "12"]
    if plan.with_audio:
        cmd += ["-af", "aresample=48000", "-ac", "2", "-t", f"{dur:.3f}", "-c:a", "aac", "-b:a", "192k"]
    else:
        cmd += ["-an"]
    return cmd + ["-movflags", "+faststart", str(out)]


def join_cmd(ffmpeg: str, plan: ExtendPlan, cont: Path, cont_meta: dict, src_meta: dict, out: Path) -> list[str]:
    """原视频前段（去掉被续写段锁定的末尾）+ tela 输出 → 完整版。前段缩放到输出尺寸；前段没声音时补静音。"""
    w, h = int(cont_meta.get("width") or 0), int(cont_meta.get("height") or 0)
    if w <= 0 or h <= 0:
        raise RuntimeError("读不到续写输出的尺寸")
    hs = f"{plan.head_seconds:.3f}"
    cmd = [ffmpeg, "-y", "-i", str(plan.source), "-i", str(cont)]
    v0 = (f"[0:v]trim=end={hs},setpts=PTS-STARTPTS,fps={FPS},scale={w}:{h}:flags=lanczos,"
          f"setsar=1,format=yuv420p[v0]")
    v1 = f"[1:v]fps={FPS},setsar=1,format=yuv420p[v1]"
    if cont_meta.get("has_audio"):
        if src_meta.get("has_audio"):
            a0 = f"[0:a]atrim=end={hs},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[a0]"
        else:
            cmd += ["-f", "lavfi", "-t", hs, "-i", "anullsrc=r=48000:cl=stereo"]
            a0 = "[2:a]aformat=channel_layouts=stereo[a0]"
        a1 = "[1:a]aresample=48000,aformat=channel_layouts=stereo[a1]"
        graph = ";".join([v0, v1, a0, a1, "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]"])
        cmd += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
    else:
        graph = ";".join([v0, v1, "[v0][v1]concat=n=2:v=1:a=0[v]"])
        cmd += ["-filter_complex", graph, "-map", "[v]"]
    return cmd + ["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
                  "-movflags", "+faststart", str(out)]
