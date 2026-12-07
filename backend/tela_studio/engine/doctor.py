# -*- coding: utf-8 -*-
"""engine.doctor — split from legacy studio/app.py."""
from __future__ import annotations

import os
import re
import subprocess
from typing import Any

from tela_studio.core.paths import ANSI_RE, BIN_DIR, TELA_EXE
from tela_studio.core.system import check_cublas_installed, get_host_ram_gb, inspect_nvidia_driver

def run_tela_doctor(models_dir: str = "") -> dict[str, Any]:
    info: dict[str, Any] = {
        "tela_exists": TELA_EXE.is_file(),
        "gpu_name": "未检测到 (需先补齐运行库或驱动)",
        "vram_total_gb": 0.0,
        "vram_free_gb": 0.0,
        "ram_total_gb": get_host_ram_gb(),
        "vram_tier": "mid",
        "raw_output": "",
    }
    drv = inspect_nvidia_driver()
    if drv["has_gpu"]:
        info["gpu_name"] = drv["gpu_name"]
        info["vram_total_gb"] = drv["vram_total_gb"]
        if drv["vram_total_gb"] >= 20.0:
            info["vram_tier"] = "high"
        elif drv["vram_total_gb"] >= 11.5:
            info["vram_tier"] = "mid"
        elif drv["vram_total_gb"] > 0:
            info["vram_tier"] = "low"
    if not TELA_EXE.is_file() or not check_cublas_installed():
        return info
    cmd = [str(TELA_EXE), "doctor"]
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    if models_dir:
        env["TELA_MODELS"] = models_dir
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(BIN_DIR),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
        )
        out = ANSI_RE.sub("", (proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        info["raw_output"] = out
        m_gpu = re.search(r"gpu\s+(.+?)\s*·\s*([0-9.]+)\s*GB\s*/\s*([0-9.]+)\s*GB", out, re.I)
        if m_gpu:
            info["gpu_name"] = m_gpu.group(1).strip()
            info["vram_free_gb"] = float(m_gpu.group(2))
            info["vram_total_gb"] = float(m_gpu.group(3))
        m_ram = re.search(r"host\s+[0-9.]+\s*GB\s*/\s*([0-9.]+)\s*GB", out, re.I)
        if m_ram:
            info["ram_total_gb"] = float(m_ram.group(1))
        total_vram = info["vram_total_gb"]
        if total_vram >= 20.0:
            info["vram_tier"] = "high"
        elif total_vram >= 11.5:
            info["vram_tier"] = "mid"
        elif total_vram > 0:
            info["vram_tier"] = "low"
    except Exception as exc:
        info["raw_output"] = f"doctor 调用异常: {exc}"
    return info
