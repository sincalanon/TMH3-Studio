# -*- coding: utf-8 -*-
"""engine.upscale — 视频页可选超分（tela RelayVSR，`--upscaler relayvsr-x2|relayvsr-x4`）。

对照 tela v0.5.20 源码（native/src/models/relayvsr/options.cpp、engine/engine.cpp）：
- `--upscaler` 自 v0.5.19 起提供，生成完在同一进程串联超分；超分阶段的选项单独构造，
  不继承主模型的 --lora，所以和 AnyFlow / Pika 等 LoRA 可以同时用。
- x4 自 v0.5.20 起（PR #291）。tela 按别名在 diffusion_models/ 与 upscale_models/ 找权重：
  文件名同时含 relayvsr 与 x2/x4、且不含 vae/flash；Flash VAE 在 vae/ 找
  relayvsr_flash_vae_x{2,4}_{fp32,bf16,fp16}.safetensors。缺 VAE 时 tela 直接报错，所以提交前先查。
- 权重：Comfy-Org/RelayVSR（Apache-2.0，魔搭与 HF 均有），每档 DiT ≈ 5.2 GB + VAE ≈ 0.13 GB。
"""
from __future__ import annotations

from pathlib import Path

from tmh3_studio.engine.version import RECOMMENDED_TELA, UPSCALER_MIN_TELA, UPSCALER_X4_MIN_TELA, TelaCapabilities

UPSCALE_MODES = ("off", "x2", "x4")
_DIT_FOLDERS = ("upscale_models", "diffusion_models")


def find_relayvsr(models_dir: str, scale: str) -> dict[str, str]:
    """返回 {"dit": 文件名, "vae": 文件名}，缺哪个哪个为空串（规则与 tela 的别名查找一致）。"""
    root = Path(models_dir) if models_dir else None
    out = {"dit": "", "vae": ""}
    if not root or not root.is_dir():
        return out
    for folder in _DIT_FOLDERS:
        d = root / folder
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.safetensors")):
            low = p.name.lower()
            if "relayvsr" in low and scale in low and "vae" not in low and "flash" not in low:
                out["dit"] = p.name
                break
        if out["dit"]:
            break
    vd = root / "vae"
    if vd.is_dir():
        for p in sorted(vd.glob("*.safetensors")):
            low = p.name.lower()
            if low.startswith(f"relayvsr_flash_vae_{scale}_"):
                out["vae"] = p.name
                break
    return out


def available_upscales(models_dir: str) -> list[str]:
    return [s for s in ("x2", "x4") if all(find_relayvsr(models_dir, s).values())]


def upscaler_flags(models_dir: str, mode: str, caps: TelaCapabilities) -> list[str]:
    mode = (mode or "off").lower()
    if mode in ("", "off", "none"):
        return []
    if mode not in UPSCALE_MODES:
        raise RuntimeError(f"不支持的超分档位「{mode}」，可选 off / x2 / x4")
    if not caps.upscaler:
        raise RuntimeError(f"RelayVSR 超分需要 tela ≥ {UPSCALER_MIN_TELA}，当前为 {caps.version or '未知版本'}；请升级到推荐版本 {RECOMMENDED_TELA}。")
    if mode == "x4" and not caps.upscaler_x4:
        raise RuntimeError(f"RelayVSR 4× 需要 tela ≥ {UPSCALER_X4_MIN_TELA}，当前为 {caps.version}；可先用 2×，或升级到 {RECOMMENDED_TELA}。")
    found = find_relayvsr(models_dir, mode)
    if not all(found.values()):
        miss = "超分模型" if not found["dit"] else "Flash VAE"
        raise RuntimeError(f"未找到 RelayVSR {mode[1:]}× 的{miss}，请在『模型管家』下载「RelayVSR {mode[1:]}× 超分」两项后重试。")
    return ["--upscaler", f"relayvsr-{mode}"]
