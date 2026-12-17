# -*- coding: utf-8 -*-
"""engine.swap_prompt — split from legacy studio/app.py."""
from __future__ import annotations

from pathlib import Path
import re


_COMPLETE_PROMPT_RE = re.compile(
    r"<Video\s+\d+>|<Audio\s+\d+>|^\s*(subject_definitions:|integrated_multimodal_description:)",
    re.IGNORECASE | re.MULTILINE,
)
_SWAP_WRAP_HEAD = "replace the "
_SWAP_WRAP_MID = " in <video 1> with a single character ("


def is_complete_prompt(text: str) -> bool:
    """A text that already addresses references by tag or uses the H3 section format is a full prompt."""
    return bool(_COMPLETE_PROMPT_RE.search(text or ""))


def build_swap_prompt(
    *,
    role_desc: str,
    target_desc: str = "",
    char_type: str = "realistic",
    prompt_style: str = "concise",
    is_turnaround: bool = False,
    keep_bg: bool = True,
    blur_mode: str = "none",
    keep_audio: bool = True,
    extra_count: int = 0,
) -> str:
    """Fallback swap prompt builder; must stay in sync with buildSwapPrompt() in static/index.html.
    Structure validated on the Ref2VA checkpoint 2026-12-03 (single-person and crowd swaps, no guide blur):
    a clean edit instruction that names WHO is replaced is what makes the swap happen."""
    desc = role_desc.strip() or "the character"
    target_raw = target_desc.strip()
    blurred = blur_mode != "none"
    if target_raw:
        target_short = f"the blurred {target_raw}" if blurred else f"the {target_raw}"
    else:
        target_short = "the blurred person" if blurred else "the main person"
    lead = {"cartoon_3d": "the 3D cartoon character", "anime": "the anime character"}.get(char_type, "the character")
    turnaround_note = (
        " (which is a multi-view character turnaround sheet of a single character; render only ONE character)"
        if is_turnaround
        else ""
    )
    extra_tags = ", ".join(f"<Picture {i}>" for i in range(2, extra_count + 2))
    extra_clause = f", incorporating details from {extra_tags}," if extra_tags else ","

    if char_type == "cartoon_3d":
        retained = (
            "the 3D cartoon design, head-to-body proportions, limb length, surface texture and expression style "
            "from <Picture 1> are retained, without stretching into human proportions"
        )
        motion_tail = " onto its original compact cartoon body"
    elif char_type == "anime":
        retained = "the anime character design, facial style, hair, outfit and stylized proportions from <Picture 1> are retained"
        motion_tail = ""
    else:
        retained = "the face, hairstyle and outfit from <Picture 1> are retained"
        motion_tail = ""
    others = "other people, scene background, camera movement and lighting" if keep_bg else "other people and camera movement"

    if prompt_style == "h3_6section":
        lines = ["subject_definitions:", f"<Subject 1> is {lead} {desc} from <Picture 1>{turnaround_note}."]
        lines += [
            f"<Picture {i}> provides supplementary outfit/prop/scene details for <Subject 1>."
            for i in range(2, extra_count + 2)
        ]
        lines += [
            f"<Subject 2> is {target_short} in <Video 1>, the one being replaced.",
            f"<Subject 3> is everything else in <Video 1>: the {others}.",
            "<Video 1> is the source video for the target video edit.",
        ]
        if keep_audio:
            lines.append("<Audio 1> is the synchronized audio track of <Video 1> and is reused in the target video.")
        compact_note = ", keeping its whole compact cartoon body in proportion" if char_type == "cartoon_3d" else ""
        lines += [
            "",
            "summary:",
            f"[video editing + reference generation{' + audio reuse' if keep_audio else ''}] The target video is an edited "
            "version of <Video 1>. <Subject 2> is fully replaced by <Subject 1>, who stands in the same position and "
            "performs the same actions. Everything else in <Subject 3> stays as it is in <Video 1>.",
            "",
            "retention_analysis:",
            f"<Subject 1> (appears in [Shot 1]): fully_preserved - {retained}.",
            "<Subject 2> (position, actions and blocking): attribute_transfer - the exact position, posture, movements "
            f"and timing of <Subject 2> are transferred onto <Subject 1>{motion_tail}.",
            f"<Subject 3> (appears in [Shot 1]): fully_preserved - the {others} stay exactly as in <Video 1>.",
        ]
        if keep_audio:
            lines.append("<Audio 1>: fully_copy - <Audio 1> is reused 1:1 as the target video's complete final audio track.")
        lines += [
            "",
            "detailed_description:",
            f"[Shot 1] In the same framing as <Video 1>, <Subject 1> ({desc}) stands exactly where {target_short} stood "
            f"and repeats the same actions with the same timing{compact_note}{extra_clause} {target_short} is fully "
            f"replaced by <Subject 1>. The {others} stay exactly as in <Video 1>.",
            "",
            "overall_soundscape:",
            "The audio of <Audio 1> continues unchanged throughout the video." if keep_audio else "Natural ambient sound matching the scene.",
            "",
            "non_diegetic_music:",
            "N/A",
        ]
        return "\n".join(lines)

    return (
        f"Replace {target_short} in <Video 1> with a single character ({desc}) from <Picture 1>{turnaround_note}, "
        f"with {retained}{extra_clause} repeating the same actions and timing, keeping the {others} from <Video 1>."
    )


def unwrap_nested_swap_prompt(prompt: str) -> str:
    """Defense-in-depth for stale pages: the concise template wraps the role description as
    'Replace the <person> in <Video 1> with a single character (<desc>) from <Picture 1>, ...'.
    When <desc> is itself a complete pasted prompt, return the inner prompt instead of the double-wrapped text."""
    text = (prompt or "").strip()
    low = text.lower()
    if not low.startswith(_SWAP_WRAP_HEAD):
        return text
    mid = low.find(_SWAP_WRAP_MID)
    if mid == -1:
        return text
    open_idx = mid + len(_SWAP_WRAP_MID) - 1
    depth = 0
    close_idx = -1
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                close_idx = i
                break
    if close_idx == -1 or not text[close_idx + 1:].lstrip().lower().startswith("from <picture 1>"):
        return text
    inner = text[open_idx + 1:close_idx].strip()
    return inner if is_complete_prompt(inner) else text


def is_video_path(p: str) -> bool:
    return Path(p).suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".avi")


# Resolution the guide video is fed to the model at (`--ref guide.mp4:<mp>` -> guide_megapixels). tela's
# default is 0.23; 0.46 kept cartoon head-to-body proportions clearly closer to the reference sheet in
# repeated A/B runs on 2026-12-03, at roughly +40% sampling time.
GUIDE_MP_CARTOON = "0.46"


def resolve_guide_mp(guide_mp: str, char_type: str) -> str:
    """Returns the bare megapixel number for the `--ref guide.mp4:<N>mp` suffix, or '' for tela's default.
    '' or 'auto' -> cartoon_3d uses the finer guide, everything else keeps tela's default (0.23)."""
    val = (guide_mp or "auto").strip().lower()
    if val in ("", "auto"):
        val = GUIDE_MP_CARTOON if char_type == "cartoon_3d" else "0.23"
    val = val[:-2] if val.endswith("mp") else val
    try:
        num = float(val)
    except ValueError as exc:
        raise ValueError(f"参考视频精细度必须是数字（如 0.46）：{guide_mp!r}") from exc
    if not (0.05 <= num <= 4.0):
        raise ValueError(f"参考视频精细度超出合理范围 (0.05~4)：{guide_mp!r}")
    return "" if abs(num - 0.23) < 1e-6 else f"{num:g}"


def is_audio_path(p: str) -> bool:
    return Path(p).suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg")


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_build_swap_prompt = build_swap_prompt
_is_audio_path = is_audio_path
_is_complete_prompt = is_complete_prompt
_is_video_path = is_video_path
_resolve_guide_mp = resolve_guide_mp
_unwrap_nested_swap_prompt = unwrap_nested_swap_prompt
