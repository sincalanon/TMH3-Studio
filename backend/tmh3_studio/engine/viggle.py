# -*- coding: utf-8 -*-
"""engine.viggle — 视频换人的 Viggle Remake 模式（`tela render --preset viggle-remake`）。

对照 tela v0.5.20 源码与 Viggle/Viggle-Remake 官方说明（PROMPTING.md）：
- preset：remake=on、lora=none、euler、cfg 1.0、7 点 knots（6 步）、audio=forced、megapixels=0.38、
  keyframe-until=0.9、spark=on；需显式 --checkpoint（viggle_remake_swap_*）。v0.4.37 起就有。
- 参考顺序固定为 [原视频, 角色图…]：1 段原视频 + 1–4 张图（geometry.cpp 拒绝 0 张图 / 多段视频 / --frames 1）。
- 原视频不用打码；官方示例 `--ref source.mp4:0.28mp` 比 1:1 原视频省约 27.5% 时间。
- 不传 --frames 时 tela 按原视频帧数 clip 到 17k+5；原视频帧数不足会报错，所以不传。
- 声音只继承不生成：原视频静音则成片静音。
- 提示词必须是 H3 六段式，写成「目标视频的样子」而不是指令（官方三条习惯）。
- --pins：给每张图一个原视频帧号或 none，数量必须和图片数一致。
"""
from __future__ import annotations

from pathlib import Path

VIGGLE_MAX_SECONDS = 9.4  # 官方单段示例最长 226 帧（9.4 s），更长的原视频按这个长度截断
VIGGLE_MAX_PICTURES = 4
GUIDE_MP = "0.28"


def list_viggle_checkpoints(models_dir: str) -> list[str]:
    d = Path(models_dir) / "diffusion_models" if models_dir else None
    if not d or not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.safetensors")):
        low = p.name.lower()
        if "viggle" in low and "remake" in low and "swap" in low and p.stat().st_size > 1024 * 1024:
            out.append(p.name)
    return out


def pick_viggle_checkpoint(models_dir: str, requested: str, vram_gb: float) -> str:
    found = list_viggle_checkpoints(models_dir)
    req = (requested or "").strip()
    if req and req != "auto":
        if req in found:
            return req
        if "viggle" in req.lower():
            raise RuntimeError(f"找不到 Viggle Remake 模型 {req}，请在『模型管家』下载后重试。")
        # 手动选了普通 H3 主模型：Viggle 模式用不了，改走自动
    if not found:
        raise RuntimeError(
            "Viggle Remake 模式需要单独的换人主模型（viggle_remake_swap，INT8 约 21 GB / INT4 约 11.8 GB），"
            "请先在『模型管家』下载「Viggle Remake 换人模型」。"
        )

    def rank(name: str) -> tuple[int, str]:
        low = name.lower()
        if "nvfp4" in low:
            return (2, low)  # 只适合 Blackwell，不自动选
        if "int4" in low:
            return (0 if 0 < vram_gb < 24 else 1, low)
        return (1 if 0 < vram_gb < 24 else 0, low)

    return sorted(found, key=rank)[0]


def viggle_quant_flags(ckpt: str) -> list[str]:
    low = ckpt.lower()
    if "nvfp4" in low:
        return []  # tela 自动选 dit=nvfp4
    if "int4" in low:
        return ["--quant", "dit=w4a8"]
    return ["--quant", "dit=int8", "--quant", "text=int8"]


def build_viggle_prompt(
    *,
    role_desc: str,
    target_desc: str = "",
    char_type: str = "realistic",
    is_turnaround: bool = False,
    keep_bg: bool = True,
    has_audio: bool = True,
    extra_count: int = 0,
    pin_frame: int = -1,
) -> str:
    """Viggle Remake 用的六段式提示词：描述目标视频，在 retention_analysis 写清楚哪里变、哪里不变。"""
    desc = role_desc.strip().rstrip(".") or "the new character"
    target = target_desc.strip()
    target_short = f"the {target}" if target else "the main person"
    lead = {"cartoon_3d": "3D cartoon character", "anime": "anime character"}.get(char_type, "character")
    if pin_frame >= 0:
        pic1 = f"<Picture 1> is a frame of the target video at source frame {pin_frame}, showing <Subject 1> in place of {target_short}."
    elif is_turnaround:
        pic1 = "<Picture 1> is a multi-view turnaround sheet of one single character; only one instance of it appears in the video."
    else:
        pic1 = "<Picture 1> is the reference image of the new character."
    if char_type == "cartoon_3d":
        retained = "the 3D cartoon design, head-to-body proportions, limb length, surface texture and colors"
    elif char_type == "anime":
        retained = "the anime character design, facial style, hairstyle, outfit and stylized proportions"
    else:
        retained = "the face, hairstyle, hair color, every clothing layer and its colors, and accessories"
    kept = (
        "the camera framing and movement, the location, the lighting, every other person, and the motion and timing of the performance"
        if keep_bg
        else "the camera framing and movement, every other person, and the motion and timing of the performance"
    )

    lines = ["subject_definitions:", "<Video 1> is the source video for the editing task.", pic1]
    lines += [f"<Picture {i}> shows additional outfit, prop or scene details of <Subject 1>." for i in range(2, extra_count + 2)]
    lines.append(f"<Subject 1> is the {lead} in <Picture 1>: {desc}. It replaces {target_short} in <Video 1>.")
    lines += [
        "",
        "summary:",
        f"[video editing + character replacement] The target video is an edited version of <Video 1> in which {target_short} "
        f"becomes <Subject 1>, looking exactly as in <Picture 1>. The shots, {kept} are kept.",
        "",
        "retention_analysis:",
        f"<Video 1> (source video editing): fully_preserved - {kept} are copied frame for frame; only {target_short} changes."
        + ("" if keep_bg else " The background may follow <Picture 1>."),
        "<Picture 1> (appears in [Shot 1]): reference - the look of <Subject 1> is taken from <Picture 1>.",
    ]
    lines += [f"<Picture {i}> (appears in [Shot 1]): reference - details of <Subject 1>." for i in range(2, extra_count + 2)]
    lines += [
        f"<Subject 1> (appears in [Shot 1]): fully_preserved - {retained} from <Picture 1> stay identical in every frame.",
        "",
        "detailed_description:",
        f"[Shot 1] In the same framing as <Video 1>, <Subject 1>, {desc}, is exactly where {target_short} was and performs the same "
        "movements with the same timing"
        + (", keeping its compact cartoon body proportions" if char_type == "cartoon_3d" else "")
        + ". In every frame, including turns and when the back faces the camera, <Subject 1> looks exactly as in <Picture 1>, "
        f"with its own hairstyle and clothing: nothing of the hair, face or clothing of {target_short} remains. "
        "Everything else stays as in <Video 1>. No burned-in subtitles or on-screen text are visible.",
        "",
        "overall_soundscape:",
        "The source soundtrack of <Video 1> continues throughout." if has_audio else "Silence.",
        "",
        "non_diegetic_music:",
        "N/A",
    ]
    return "\n".join(lines)


def viggle_render_args(
    *,
    guide: Path,
    pictures: list[Path],
    pin_frame: int = -1,
    size: str = "",
    audio_mode: str = "auto",
) -> list[str]:
    """--ref 顺序：原视频在前，角色图在后；--pins 数量与图片一致。"""
    if not pictures:
        raise RuntimeError("Viggle Remake 至少需要 1 张角色图。")
    pics = pictures[:VIGGLE_MAX_PICTURES]
    args = ["--ref", f"{guide}:{GUIDE_MP}mp"]
    for p in pics:
        args += ["--ref", str(p)]
    if pin_frame >= 0:
        args += ["--pins", ",".join([str(pin_frame)] + ["none"] * (len(pics) - 1))]
    if size:
        args += ["--size", size]
    if audio_mode == "none":
        args += ["--audio", "none"]
    return args
