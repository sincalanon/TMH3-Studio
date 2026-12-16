# -*- coding: utf-8 -*-
"""8G 以内显卡 / 16–32 GB 内存主机的参数编排（2026-12-16 起项目主方向）。

对照 tela v0.5.22 文档（docs/cli.md 参数表、README「Sub-3 GB VRAM & 8 GiB Host RAM Scaling」）：
- `--vram-budget <N>gb`：硬显存上限。官方在 4090/3090 上把上限压到 8 / 6 / 4 / 3 GB 实测，
  8 秒 736×1312 Ref2VA 只慢 1.2%–4.1%（3 GB 慢 9%–18%）。
- `--ram-budget <N>gb` + `--spill-dir <dir>`：内存上限，放不下的权重块从 NVMe 溢出目录流式读取；
  官方 3 GB 显存 + 8 GiB 内存也能单次出片。README 自 0.5.18 起出现该参数（0.5.21 补齐文档）。
- `--text-encoder <2B> --plato-key <key>`（v0.5.19+，PR「native Plato Keys」）：用 Qwen3-VL-2B（约 3.6 GB）
  加 42 MB 线性映射替代 32B 文本编码器（INT8 25.6 GB / INT4 14.7 GB），内存占用小一个量级；
  画面与 32B 不逐像素一致（官方矩阵 2B 对 32B INT8 的 PSNR 约 10–30 dB），语义一致。
- `--preview on`：0.5.22 起（PR #390）会在联网时自动从 Hugging Face 下载 9.9 MB 的 TAEH3 预览解码器并占少量显存；
  国内网络可能卡住，故 0.5.22+ 改传 `--preview linear`，与旧版的线性预览行为一致。

>16 GB 显卡不再单独调优：按 tela 的 auto 处理，不加 --vram-budget。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from tmh3_studio.engine.version import TelaCapabilities

# 显存分档：(显存上限 GB, 传给 tela 的 --vram-budget)。Windows 桌面 + 0.5.22 的 WDDM 预留（5.5–9.5 GB 档 640 MiB）
# 要占掉一部分，所以 budget 比物理显存低 1.5–2 GB。
VRAM_TIERS: list[tuple[float, str]] = [
    (4.8, "3gb"),   # 4 GB 卡（GTX 1650 / RTX 3050 4G 笔记本）
    (6.8, "4gb"),   # 6 GB 卡（RTX 2060 / 3060 笔记本 6G / 4050）
    (8.8, "6gb"),   # 8 GB 卡（RTX 3060 Ti / 3070 / 4060 / 5060）
    (13.0, "10gb"),  # 10–12 GB 卡
    (17.5, "14gb"),  # 16 GB 卡（W4A8 Ref2VA 不加上限会冲到 17.1 GiB）
]
LOW_VRAM_STEP_DOWN = True  # 「低显存」策略：再降一档

PLATO_TEXT_ENCODER = "qwen3vl_2b_instruct.safetensors"  # 放在 text_encoders/
PLATO_KEY = "qwen3vl_2b_to_h3_32b_ridge.safetensors"  # 放在 plato_keys/
RAM_BUDGET_CHOICES = ("auto", "8gb", "12gb", "16gb", "24gb")
TEXT_ENCODER_MODES = ("auto", "plato_2b")
LOWRAM_BUNDLE_MAX_GB = 20.0  # 一键配齐：内存 ≤ 20 GB（即 16 GB 机器）默认装 2B + Plato Key


def vram_budget_for(vram_total_gb: float, vram_policy: str = "auto") -> str:
    """按物理显存选 --vram-budget；返回空串表示不加（未知显存或 >16 GB 交给 tela auto）。"""
    if vram_total_gb <= 0:
        return "3gb" if vram_policy == "low_vram" else ""
    idx = next((i for i, (cap, _) in enumerate(VRAM_TIERS) if vram_total_gb <= cap), None)
    if idx is None:
        # >16 GB：不再维护专门策略；「低显存」时按 16 GB 档处理
        return VRAM_TIERS[-1][1] if vram_policy == "low_vram" else ""
    if vram_policy == "low_vram" and LOW_VRAM_STEP_DOWN:
        idx = max(0, idx - 1)
    return VRAM_TIERS[idx][1]


def vram_budget_flags(vram_total_gb: float, vram_policy: str = "auto") -> list[str]:
    vb = vram_budget_for(vram_total_gb, vram_policy)
    return (["--vram-budget", vb] if vb else []) + ["--qkv-chunk", "auto"]


def _norm_budget(v: Any) -> str:
    s = str(v or "").strip().lower().replace(" ", "")
    if not s or s == "auto":
        return ""
    if s.isdigit():
        s += "gb"
    return s


def host_memory_flags(cfg: dict[str, Any], caps: TelaCapabilities) -> list[str]:
    """--ram-budget / --spill-dir：只在用户设置过且 tela 支持时才传，默认交给 tela 自己测内存。"""
    if not caps.ram_budget:
        return []
    flags: list[str] = []
    rb = _norm_budget(cfg.get("ram_budget"))
    if rb:
        flags += ["--ram-budget", rb]
    sd = str(cfg.get("spill_dir") or "").strip().strip('"')
    if sd:
        flags += ["--spill-dir", sd]
    return flags


def plato_files(models_dir: str | Path) -> tuple[Path, Path]:
    root = Path(models_dir) if models_dir else Path()
    return root / "text_encoders" / PLATO_TEXT_ENCODER, root / "plato_keys" / PLATO_KEY


def text_encoder_flags(cfg: dict[str, Any], models_dir: str, caps: TelaCapabilities) -> list[str]:
    """极省内存模式：Qwen3-VL-2B + Plato Key。缺版本或缺文件时直接报错（静默回退会把 32B 塞进小内存）。"""
    if str(cfg.get("text_encoder_mode") or "auto") != "plato_2b":
        return []
    if not caps.plato_key:
        raise RuntimeError(
            f"「极省内存（2B 文本编码器）」需要 tela ≥ 0.5.19，当前为 {caps.version or '未知版本'}；"
            f"请在『设置 → 版本』升级到推荐版本 {caps.recommended}，或把文本编码器改回「标准」。"
        )
    enc, key = plato_files(models_dir)
    missing = [p.name for p in (enc, key) if not (p.is_file() and p.stat().st_size > 1024 * 1024)]
    if missing:
        raise RuntimeError(
            "「极省内存（2B 文本编码器）」缺少文件：" + "、".join(missing)
            + "；请在『模型管家』下载「Qwen3-VL 2B 文本编码器」和「Plato Key 2B」，或把文本编码器改回「标准」。"
        )
    return ["--text-encoder", str(enc), "--plato-key", PLATO_KEY]


def preview_flags(caps: TelaCapabilities) -> list[str]:
    return ["--preview", "linear" if caps.preview_linear else "on"]


def _strip_text_quant(cmd: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for i, a in enumerate(cmd):
        if skip:
            skip = False
            continue
        if a == "--quant" and i + 1 < len(cmd) and cmd[i + 1].startswith("text="):
            skip = True
            continue
        out.append(a)
    return out


def apply_lowmem_flags(cmd: list[str], cfg: dict[str, Any], caps: TelaCapabilities) -> list[str]:
    """出片命令统一收尾：预览方式 + 内存预算 + 文本编码器。用户在「高级参数」里写过的同名参数不覆盖。"""
    cmd = list(cmd)
    te = [] if "--text-encoder" in cmd else text_encoder_flags(cfg, cfg.get("models_dir", ""), caps)
    if te:
        cmd = _strip_text_quant(cmd)  # text=int8 等是给 32B 用的，2B + Plato Key 不需要
        cmd += te
    host = host_memory_flags(cfg, caps)
    for flag in ("--ram-budget", "--spill-dir"):
        if flag in host and flag not in cmd:
            i = host.index(flag)
            cmd += host[i:i + 2]
    if "--preview" not in cmd:
        cmd += preview_flags(caps)
    return cmd
