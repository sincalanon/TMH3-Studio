# -*- coding: utf-8 -*-
"""engine.refs — 多参（Ref2VA）参考素材 → tela `--ref` 参数。

纯函数、无副作用，便于单测；版本差异全部经 engine.version.capabilities() 决定。
tela 规则：
- 图片 `--ref img.png[:WxH|:Xmp]` → <Picture N>
- 视频 `--ref clip.mp4[:Xmp]`（可重复，≤16 段）→ <Video K>，各自保留比例与原声 <Audio j>
- 音频 `--ref voice.wav` → <Audio N>
参考顺序 = 命令行顺序 = 标签编号，所以前端的排序会原样传到 tela。
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re

from tmh3_studio.engine.swap_prompt import _is_audio_path, _is_video_path
from tmh3_studio.engine.version import RECOMMENDED_TELA, TelaCapabilities

_MP_RE = re.compile(r"^\d+(?:\.\d+)?mp$", re.I)


def normalize_mp(value: str | None) -> str:
    """'0.23' / '0.23mp' / '' → '0.23mp' / ''；非法值返回 ''（交给 tela 默认）。"""
    v = (value or "").strip().lower()
    if not v or v == "auto":
        return ""
    if re.match(r"^\d+(?:\.\d+)?$", v):
        v += "mp"
    return v if _MP_RE.match(v) else ""


@dataclass
class RefPlan:
    args: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)  # 与 args 中每个 --ref 一一对应
    n_images: int = 0
    n_videos: int = 0
    n_audios: int = 0
    warnings: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)


def build_multiref(items: list[str], mps: list[str] | None, caps: TelaCapabilities) -> RefPlan:
    """items 为本地路径（顺序即编号）；mps 与 items 等长，可为空串（=自动）。"""
    mps = list(mps or [])
    plan = RefPlan()
    clean = [(p.strip(), normalize_mp(mps[i] if i < len(mps) else "")) for i, p in enumerate(items) if p and p.strip()]
    n_img_total = sum(1 for p, _ in clean if not _is_video_path(p) and not _is_audio_path(p))
    img_cap = "0.92mp" if n_img_total <= 2 else "0.5mp"  # 与旧版一致：图多时降分辨率保显存

    for path, mp in clean:
        if _is_video_path(path):
            if plan.n_videos >= caps.max_ref_videos:
                plan.dropped.append(path)
                continue
            plan.n_videos += 1
            plan.args += ["--ref", f"{path}:{mp}" if mp else path]
            plan.tags.append(f"<Video {plan.n_videos}>")
        elif _is_audio_path(path):
            plan.n_audios += 1
            plan.args += ["--ref", path]
            plan.tags.append(f"<Audio {plan.n_audios}>")
        else:
            if plan.n_images >= caps.max_ref_images:
                plan.dropped.append(path)
                continue
            plan.n_images += 1
            plan.args += ["--ref", f"{path}:{mp or img_cap}"]
            plan.tags.append(f"<Picture {plan.n_images}>")

    if plan.dropped:
        if not caps.multi_ref_video and any(_is_video_path(p) for p in plan.dropped):
            plan.warnings.append(
                f"当前 tela {caps.version or '(未知版本)'} 不支持多段参考视频，已只使用第 1 段；升级到 ≥ 0.4.36（推荐 {RECOMMENDED_TELA}）可用全部视频"
            )
        else:
            plan.warnings.append(f"参考素材超出上限，已忽略 {len(plan.dropped)} 个")
    if plan.n_videos >= 2 and not caps.codec_motion_fix:
        plan.warnings.append(f"多段参考视频在 tela < 0.5.1 上存在运动矢量 / rope mask 错位问题，建议升级到 {RECOMMENDED_TELA}")
    return plan
