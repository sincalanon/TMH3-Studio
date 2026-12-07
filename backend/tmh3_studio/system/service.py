# -*- coding: utf-8 -*-
"""system.service — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any

from tmh3_studio.core.paths import OUTPUT_DIR, USERDATA_DIR
from tmh3_studio.core.system import _cpu_usage_percent

# 性能数据缓存：避免前端轮询反复触发采集（nvidia-smi 也要启动进程）
_PERF_CACHE: dict[str, Any] = {}
_PERF_CACHE_TS: float = 0.0
_PERF_CACHE_TTL = 1.5


def collect_performance() -> dict[str, Any]:
    """实时性能：CPU 占用 / 内存已用与总量 / GPU 显存已用与总量。带 1.5 秒缓存，避免轮询反复采集。"""
    global _PERF_CACHE, _PERF_CACHE_TS
    now = time.time()
    if _PERF_CACHE and (now - _PERF_CACHE_TS) < _PERF_CACHE_TTL:
        cached = dict(_PERF_CACHE)
        cached["cached"] = True
        return cached

    cpu_pct = _cpu_usage_percent()
    mem_used_gb = 0.0
    mem_total_gb = 0.0
    vram_used_mb = 0.0
    vram_total_mb = 0.0
    gpu_name = ""
    has_gpu = False

    if os.name == "nt":
        # 内存：用 GlobalMemoryStatusEx 换算的已用百分比 * 总量
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                mem_total_gb = st.ullTotalPhys / (1024 ** 3)
                mem_used_gb = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
        except Exception:
            pass
    else:
        try:
            import psutil  # type: ignore
            cpu_pct = round(psutil.cpu_percent(interval=0.2), 1)
            vm = psutil.virtual_memory()
            mem_total_gb = vm.total / (1024 ** 3)
            mem_used_gb = vm.used / (1024 ** 3)
        except Exception:
            pass

    # 显存：nvidia-smi 总用量/总量 + 显卡名（已有 inspect_nvidia_driver 复用）
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if r.returncode == 0 and r.stdout.strip():
            parts = [p.strip() for p in r.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 3:
                gpu_name = parts[0]
                vram_used_mb = float(parts[1])
                vram_total_mb = float(parts[2])
                has_gpu = vram_total_mb > 0
    except Exception:
        pass

    cpu_pct = max(0.0, min(100.0, round(cpu_pct, 1)))
    mem_total_gb = round(mem_total_gb, 1)
    mem_used_gb = round(min(mem_used_gb, mem_total_gb), 1)
    vram_used_mb = round(vram_used_mb, 0)
    vram_total_mb = round(vram_total_mb, 0)
    result = {
        "cpu": {
            "percent": cpu_pct,
        },
        "memory": {
            "used_gb": mem_used_gb,
            "total_gb": mem_total_gb,
            "percent": round(mem_used_gb / mem_total_gb * 100, 1) if mem_total_gb else 0.0,
        },
        "vram": {
            "used_mb": vram_used_mb,
            "total_mb": vram_total_mb,
            "used_gb": round(vram_used_mb / 1024, 1),
            "total_gb": round(vram_total_mb / 1024, 1),
            "percent": round(vram_used_mb / vram_total_mb * 100, 1) if vram_total_mb else 0.0,
            "gpu_name": gpu_name,
            "has_gpu": has_gpu,
        },
        "time": datetime.datetime.now().strftime("%H:%M:%S"),
        "cached": False,
    }
    _PERF_CACHE = dict(result)
    _PERF_CACHE_TS = now
    return result


def clean_generated_cache() -> dict[str, Any]:
    """清理生成缓存：outputs/cache 下的临时文件，以及根目录 .tmp/.part 临时文件。作品本身不动。"""
    freed = 0
    count = 0
    cache_dir = OUTPUT_DIR / "cache"
    patterns: list[Path] = []
    if cache_dir.is_dir():
        for p in cache_dir.iterdir():
            if p.is_file():
                patterns.append(p)
            elif p.is_dir() and p.name.startswith("_vlm_"):
                patterns.append(p)
    # 下载残留的 .part / .tmp
    for base in (OUTPUT_DIR, USERDATA_DIR):
        if base.is_dir():
            for p in base.rglob("*"):
                if p.is_file() and (p.name.endswith(".part") or p.name.endswith(".tmp")):
                    patterns.append(p)
    seen: set[str] = set()
    for p in patterns:
        key = str(p.resolve())
        if key in seen:
            continue
        seen.add(key)
        try:
            size = p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
            freed += size
            count += 1
        except Exception:
            pass
    return {"ok": True, "files": count, "freed_mb": round(freed / (1024 ** 2), 1)}
