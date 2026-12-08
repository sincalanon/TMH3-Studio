# -*- coding: utf-8 -*-
"""engine.version — 探测本机 tela 版本与 C ABI，并给出按版本区分的能力表。

背景（2026-12-08 对照 sfumato-ai/tela 源码核实）：
- v0.4.37 → v0.5.1：`tela render/refmod/serve/doctor/quantize` 五个子命令与全部 CLI 参数
  **完全一致**（usage_text 逐字相同，render 参数键集合相同）。所谓「子命令重组」是源码层面
  把 native/apps/h3/main.cpp 拆成 native/apps/tela/{render,serve,refmod,...}.cpp，
  同时 C ABI 从 v3 升到 v4（只影响链接 libtela 的程序，我们走 CLI 不受影响）。
- v0.5.1 修复：codec 运动矢量读取错误、rope mask 未对齐（影响 Ref2VA 参考视频 / codec ref-tokens）。
- v0.5.2 起：`--ref-tokens codec` 需要 CodecOPSD 的 :ref LoRA（换人页 use_codecopsd 已自动加）。
- 多段参考视频（repeatable `--ref <video>[:Xmp]`，最多 16 段 <Video 1..K>）自 v0.4.36 起支持。
- `--spark` 在 0.4.37 / 0.5.1 / 0.5.8 均存在（旧代码误以为 0.5.0 移除，已纠正）。

所以适配策略是「按检测到的版本选择能力」，而不是两套命令行。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import os
import re
import subprocess
from typing import Any

from tmh3_studio.core.paths import ROOT_DIR, TELA_EXE

MAX_REF_VIDEOS = 16  # tela 文档：一次 Ref2VA 最多 16 段参考视频
MAX_REF_IMAGES = 12  # 沿用旧版界面上限（<Picture 1..12>）

_VERSION_RE = re.compile(r"tela\s+v?(\d+\.\d+(?:\.\d+)?)(?:\s*\(abi\s*v?(\d+)\))?", re.I)


def ver_tuple(v: str) -> tuple[int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", v or "")[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


@dataclass(frozen=True)
class TelaVersion:
    version: str = ""  # "0.5.1"；空串 = 未探测到
    abi: int | None = None
    source: str = "unknown"  # version_file | cli | unknown

    @property
    def known(self) -> bool:
        return bool(self.version)

    @property
    def tuple(self) -> tuple[int, int, int]:
        return ver_tuple(self.version)

    def at_least(self, v: str) -> bool:
        # 未知版本按「默认自带的 0.4.37」处理，与旧版行为保持一致
        cur = self.tuple if self.known else (0, 4, 37)
        return cur >= ver_tuple(v)


@dataclass(frozen=True)
class TelaCapabilities:
    version: str
    abi: int | None
    multi_ref_video: bool  # repeatable --ref <video>，<Video 1..K>
    max_ref_videos: int
    max_ref_images: int
    per_video_megapixels: bool  # --ref video.mp4:0.23mp
    codec_motion_fix: bool  # v0.5.1 修复运动矢量 / rope mask
    codec_ref_lora_required: bool  # v0.5.2+ codec ref-tokens 需要 :ref LoRA
    spark: bool
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_version_output(text: str) -> TelaVersion:
    m = _VERSION_RE.search(text or "")
    if not m:
        return TelaVersion()
    return TelaVersion(version=m.group(1), abi=int(m.group(2)) if m.group(2) else None, source="cli")


_CACHE: TelaVersion | None = None


def detect_tela_version(refresh: bool = False) -> TelaVersion:
    """优先 `tela --version`（能拿到 ABI），失败再读 bin/tela.version；结果缓存。"""
    global _CACHE
    if _CACHE is not None and not refresh:
        return _CACHE
    found = TelaVersion()
    try:
        if TELA_EXE.is_file():
            out = subprocess.run(
                [str(TELA_EXE), "--version"], capture_output=True, text=True, timeout=8,
                encoding="utf-8", errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            found = parse_version_output((out.stdout or "") + (out.stderr or ""))
    except Exception:
        found = TelaVersion()
    if not found.known:
        vf = ROOT_DIR / "bin" / "tela.version"
        try:
            if vf.is_file():
                v = vf.read_text(encoding="utf-8", errors="replace").strip().lstrip("v")
                if re.match(r"^\d+\.\d+", v):
                    found = TelaVersion(version=v, source="version_file")
        except Exception:
            pass
    if found.known and found.abi is None:
        # 版本文件不带 ABI：0.5.0 起为 v4，之前为 v3
        found = TelaVersion(found.version, 4 if found.at_least("0.5.0") else 3, found.source)
    _CACHE = found
    return found


def capabilities(v: TelaVersion | None = None) -> TelaCapabilities:
    v = v or detect_tela_version()
    multi = v.at_least("0.4.36")
    notes: list[str] = []
    if not v.known:
        notes.append("未探测到 tela 版本，按 0.4.37 处理")
    if not multi:
        notes.append("当前 tela 不支持多段参考视频（需 ≥ 0.4.36），只会使用第 1 段")
    if multi and not v.at_least("0.5.1"):
        notes.append("建议升级到 tela ≥ 0.5.1：修复了参考视频运动矢量与 rope mask 错位")
    return TelaCapabilities(
        version=v.version,
        abi=v.abi,
        multi_ref_video=multi,
        max_ref_videos=MAX_REF_VIDEOS if multi else 1,
        max_ref_images=MAX_REF_IMAGES,
        per_video_megapixels=True,
        codec_motion_fix=v.at_least("0.5.1"),
        codec_ref_lora_required=v.at_least("0.5.2"),
        spark=True,
        notes=notes,
    )


def reset_cache() -> None:
    global _CACHE
    _CACHE = None
