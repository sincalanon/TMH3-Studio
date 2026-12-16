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
- `--spark` 在 0.4.37 / 0.5.1 / 0.5.8 / 0.5.18 均存在（旧代码误以为 0.5.0 移除，已纠正）。

2026-12-11 补充（对照 v0.5.6 / v0.5.9 / v0.5.16–v0.5.19 源码与 issue 核实）：
- v0.5.6 起：NVIDIA AnyFlow 2.0 四步加速 LoRA（Ref2VA / T2VA 各一个，Apache-2.0，
  sfumato-ai/AnyFlow2-H3-safetensors），自动 euler / cfg=1.0 / shift=12/3 / 4 步，可选 6、8 步。
- v0.5.9 起（#159 NVMe 溢出）：32 GB 内存主机上 NVFP4-AWQ 文本编码器每次出片都被重新打包并
  写到 NVMe 溢出，加载从 10–21 s 变成 37–47 s（issue #190）；v0.5.18（#192）修复。
- v0.5.16 / v0.5.17：只作用于 50 个 DiT block 的 `:branch` LoRA 会整数除零崩溃（issue #187），
  v0.5.18 修复。INT4 主模型上 LoRA 走 :branch，因此受影响。
- v0.5.19 起：统一的 `--upscaler <relayvsr|seedvr2|路径>` 超分（生成后同一进程串联，超分阶段不继承主模型 LoRA）。
- v0.5.20：RelayVSR 支持 x4（`--upscaler relayvsr-x4`，此前只有 x2）；修复中文（非 UTF-8 代码页）Windows 上
  解析 nvidia-smi 输出时的 Win32 1113 报错（PR #262）。render 参数相对 0.5.18 只增不减（`--cuda-graph` 仍在）。
- v0.5.18 的 render CLI 与 0.5.1 兼容：参数键只增不减（--ref 新增可选 `:w<spec>` 窗口范围），
  参考素材扩展名白名单不变，--first-frame / --last-frame / --spark / --preview / --crf 均在。

2026-12-15 补充（对照 v0.5.21 发布说明、PR #327 / #369 与 docs/cli.md §9b 核实）：
- v0.5.21 起：`--extend <clip>[:<frames>][:at=<idx>][:no-audio][:soft]` 视频续写。默认把 clip 的画面和声音
  按 mask-bridge 锁在输出的第 0 帧起，再接着生成剩下的帧；锁定长度须在 `5+17k` 帧（带声音时 `39+51k`）上，
  `--frames` 是含锁定段在内的总帧数；不给 `--size/--megapixels` 时沿用 clip 自身尺寸（PR #369）。
  不能与 `--dub` 同用，默认锁定模式不能与 `--canvas` 同用。
- v0.5.21 已知问题（issue #385，修复 #387 合入 main 但未发版）：单次 CLI 出片时 Qwen3-VL 文本编码器
  （约 14.9 GB）一直留在内存里，24–32 GB 内存的电脑会换页 / 权重溢出变慢；另 #386 `--quant text=int4`
  渲染时并不读 pull 下来的 int4 文件（我们不传 text=int4，不受影响）。
- v0.5.22：#387 修复 #385（单次出片文本编码器不再常驻内存）；#390 把 `--preview` 统一成 auto/on/vae/linear/off，
  `on` 会联网下载 TAEH3 预览解码器，所以 0.5.22+ 传 `--preview linear`（与旧版线性预览一致）。
  已知问题 #411：Windows WDDM 显存预留（PR #405，≥15 GiB 卡 1280 MiB、5.5–9.5 GiB 卡 640 MiB）让 24 GB 卡
  INT8 关掉 CUDA Graph 慢约 10%；修复 #423 已合入未发版。8G 卡我们本来就传 --vram-budget 6gb，推断影响小（未实测）。
  2026-12-16 起项目转向 8G 以内显卡：低内存主机最怕 #385，所以推荐版本升到 0.5.22。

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
RECOMMENDED_TELA = "0.5.22"  # 推荐版本：含 #385 文本编码器常驻内存修复（#387）、视频续写、Plato Key、中文 Windows 1113 修复（#262）
ANYFLOW2_MIN_TELA = "0.5.6"
UPSCALER_MIN_TELA = "0.5.19"  # --upscaler relayvsr（2×）
UPSCALER_X4_MIN_TELA = "0.5.20"  # relayvsr-x4
EXTEND_MIN_TELA = "0.5.21"  # --extend 视频续写
RAM_BUDGET_MIN_TELA = "0.5.18"  # --ram-budget / --spill-dir（README 自 0.5.18 起列出）
PLATO_KEY_MIN_TELA = "0.5.19"  # --plato-key 小文本编码器
PREVIEW_LINEAR_MIN_TELA = "0.5.22"  # --preview linear（#390 统一预览参数）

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
    recommended: str = RECOMMENDED_TELA
    upgrade_recommended: bool = False  # 当前版本 < 推荐版本（或未知）
    anyflow2: bool = False  # v0.5.6+ AnyFlow 2.0 四步加速
    text_spill_regression: bool = False  # 0.5.9 ≤ v < 0.5.18：32GB 主机文本编码器反复溢出到 NVMe
    branch_lora_crash: bool = False  # 0.5.16 / 0.5.17：仅 block 的 :branch LoRA 崩溃
    upscaler: bool = False  # v0.5.19+ RelayVSR 2× 超分
    upscaler_x4: bool = False  # v0.5.20+ RelayVSR 4× 超分
    win_acp_1113: bool = False  # < 0.5.20：中文 Windows 上可能报 Win32 1113
    extend: bool = False  # v0.5.21+ --extend 视频续写
    oneshot_text_resident: bool = False  # 0.5.21：单次出片文本编码器常驻内存（#385）
    ram_budget: bool = False  # v0.5.18+ --ram-budget / --spill-dir
    plato_key: bool = False  # v0.5.19+ --plato-key（Qwen3-VL 2B 极省内存）
    preview_linear: bool = False  # v0.5.22+ --preview linear
    wddm_vram_floor: bool = False  # 0.5.22：Windows WDDM 显存预留（#411，修复未发版）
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
    cur = v.tuple if v.known else (0, 4, 37)
    spill = (0, 5, 9) <= cur < (0, 5, 18)
    branch_crash = (0, 5, 16) <= cur < (0, 5, 18)
    if spill:
        notes.append(f"tela {v.version} 在 32GB 内存的电脑上每次出片会多等 20–30 秒加载文本编码器（0.5.9 起的回归），升级到 {RECOMMENDED_TELA} 可修复")
    if branch_crash:
        notes.append(f"tela {v.version} 在 INT4 主模型上叠加 LoRA（:branch）可能直接崩溃，升级到 {RECOMMENDED_TELA} 可修复")
    win_1113 = cur < (0, 5, 20)
    if win_1113 and os.name == "nt":
        notes.append(f"tela {v.version or '(未知版本)'} 在中文 Windows 上可能报 Win32 1113 错误，升级到 {RECOMMENDED_TELA} 可修复")
    resident = cur == (0, 5, 21)
    if resident:
        notes.append("tela 0.5.21 单次出片时会把约 15 GB 的文本编码器一直留在内存（官方 #385，0.5.22 已修复），"
                     "32 GB 及以下内存的电脑可能明显变慢；建议升级到 " + RECOMMENDED_TELA)
    floor = cur == (0, 5, 22)
    if floor and os.name == "nt":
        notes.append("tela 0.5.22 在 Windows 上会额外预留一点显存（官方 #411，修复未发版），"
                     "Studio 已按显卡分档加了显存上限，8G 及以下的卡影响很小")
    upgrade = cur < ver_tuple(RECOMMENDED_TELA)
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
        recommended=RECOMMENDED_TELA,
        upgrade_recommended=upgrade,
        anyflow2=v.at_least(ANYFLOW2_MIN_TELA),
        text_spill_regression=spill,
        branch_lora_crash=branch_crash,
        upscaler=v.at_least(UPSCALER_MIN_TELA),
        upscaler_x4=v.at_least(UPSCALER_X4_MIN_TELA),
        win_acp_1113=win_1113,
        extend=v.at_least(EXTEND_MIN_TELA),
        oneshot_text_resident=resident,
        ram_budget=v.at_least(RAM_BUDGET_MIN_TELA),
        plato_key=v.at_least(PLATO_KEY_MIN_TELA),
        preview_linear=v.at_least(PREVIEW_LINEAR_MIN_TELA),
        wddm_vram_floor=floor,
        notes=notes,
    )


def reset_cache() -> None:
    global _CACHE
    _CACHE = None
