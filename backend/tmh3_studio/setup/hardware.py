# -*- coding: utf-8 -*-
"""首次配置向导的硬件检测与推荐（Phase 4，2026-12-17；合并了 8G 方向的显存检测）。

只读：显卡 / 显存 / 内存 / tela 版本 / CUDA 运行库 / FFmpeg / 模型目录磁盘空间，
给出显存档位、实际会传的 --vram-budget、推荐下载的模型、建议的文本编码器与视频参数上限。
"""
from __future__ import annotations

from pathlib import Path
import re
import shutil
from typing import Any

from tmh3_studio.core.config import load_config
from tmh3_studio.core.system import check_cuda_runtime_details, find_tool, get_host_ram_gb, inspect_nvidia_driver
from tmh3_studio.engine.lowmem import vram_budget_for
from tmh3_studio.engine.model_registry import scan_models_directory
from tmh3_studio.engine.version import capabilities

WIZARD_BUNDLE = "newbie_lite"

# (显存上限 GB, 档位, 视频建议上限 res, 秒)。>16 GB 不在主要维护范围，按 16G 档的建议给。
TIERS: list[tuple[float, str, int, int]] = [
    (4.8, "4G", 360, 5),
    (6.8, "6G", 480, 5),
    (8.8, "8G", 720, 8),
    (13.0, "12G", 720, 10),
    (17.5, "16G", 1080, 10),
]


def vram_tier(vram_gb: float) -> tuple[str, int, int]:
    if vram_gb <= 0:
        return "unknown", 360, 5
    for cap, name, res, secs in TIERS:
        if vram_gb <= cap:
            return name, res, secs
    return ">16G", 1080, 10


def gpu_support(name: str) -> tuple[str, str]:
    """tela 发行版只带 sm_86 / sm_89 / sm_120（RTX 30 / 40 / 50）；RTX 20（sm_75）要自行编译，sm_80 不支持。"""
    n = (name or "").upper()
    if not n:
        return "unknown", "没有检测到 NVIDIA 显卡（或驱动未安装）"
    if re.search(r"RTX\s*(30|40|50)\d\d", n) or re.search(r"RTX\s*A?\d{4}\s*ADA", n) or "RTX PRO" in n:
        return "ok", ""
    if re.search(r"RTX\s*20\d\d", n) or "TITAN RTX" in n or "QUADRO RTX" in n or re.search(r"GTX\s*16\d\d", n):
        return "source_build", "这块卡是 Turing（sm_75）：tela 官方发行包不含，需要自行从源码编译 tela"
    if re.search(r"\bA100\b|\bA800\b|\bA30\b", n):
        return "unsupported", "sm_80 计算卡 tela 不支持"
    if re.search(r"GTX\s*(9|10)\d\d", n):
        return "unsupported", "Pascal 及更老的显卡 tela 不支持（需要 RTX 20 及以上）"
    return "unknown", "未识别的显卡型号，按 RTX 30/40/50 处理"


def _disk_free_gb(path: str) -> float:
    try:
        p = Path(path) if path else Path.cwd()
        while not p.exists() and p != p.parent:
            p = p.parent
        return round(shutil.disk_usage(p).free / 1024**3, 1)
    except Exception:
        return 0.0


def hardware_report() -> dict[str, Any]:
    cfg = load_config()
    drv = inspect_nvidia_driver()
    vram = float(drv.get("vram_total_gb") or 0.0)
    ram = float(get_host_ram_gb() or 0.0)
    caps = capabilities()
    tier, max_res, max_secs = vram_tier(vram)
    support, support_msg = gpu_support(str(drv.get("gpu_name") or ""))
    models_dir = str(cfg.get("models_dir") or "")
    scan = scan_models_directory(Path(models_dir) if models_dir else None)
    bundle = [c for c in scan["catalog"] if WIZARD_BUNDLE in c.get("required_for", [])]
    missing = [c for c in bundle if not c.get("installed")]
    need_gb = round(sum(float(c.get("size_gb") or 0) for c in missing), 1)

    warnings: list[str] = []
    if support_msg and support != "ok":
        warnings.append(support_msg)
    if tier == ">16G":
        warnings.append("显存大于 16 GB：不在本项目主要维护范围，按 tela 自动处理（不加显存上限）")
    if 0 < ram < 12:
        warnings.append(f"内存只有 {ram:.0f} GB：建议文本编码器用「极省内存（2B）」，并把溢出目录放在 NVMe 固态盘")
    if caps.upgrade_recommended:
        warnings.append(f"tela {caps.version or '(未检测到)'} 低于推荐版本 {caps.recommended}，建议在『设置 → 版本』升级")
    free = _disk_free_gb(models_dir)
    if models_dir and need_gb and free and free < need_gb + 10:
        warnings.append(f"模型目录所在磁盘只剩 {free} GB，下载约需 {need_gb} GB（另需约 10 GB 溢出 / 缓存空间）")

    return {
        "gpu_name": drv.get("gpu_name") or "",
        "has_gpu": bool(drv.get("has_gpu")),
        "driver_version": drv.get("driver_version") or "",
        "driver_ok": bool(drv.get("driver_ok")),
        "vram_total_gb": vram,
        "ram_total_gb": ram,
        "vram_tier": tier,
        "gpu_support": support,
        "vram_budget": vram_budget_for(vram, str(cfg.get("vram_policy") or "auto")) or "auto",
        "tela_version": caps.version,
        "tela_recommended": caps.recommended,
        "tela_upgrade": caps.upgrade_recommended,
        "cuda_ok": bool(check_cuda_runtime_details().get("ok")),
        "ffmpeg_ok": bool(find_tool("ffmpeg") and find_tool("ffprobe")),
        "models_dir": models_dir,
        "disk_free_gb": free,
        "onboarding_done": bool(cfg.get("onboarding_done")),
        "bundle": WIZARD_BUNDLE,
        "bundle_models": [
            {"id": c["id"], "name": c["name"], "size_gb": c.get("size_gb", 0), "installed": bool(c.get("installed"))}
            for c in bundle
        ],
        "download_gb": need_gb,
        "suggested_text_encoder": "plato_2b" if 0 < ram < 12 else "auto",
        "suggested_ram_budget": "auto",
        "video_max_res": max_res,
        "video_max_seconds": max_secs,
        "warnings": warnings,
    }
