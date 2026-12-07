# -*- coding: utf-8 -*-
"""Tela Studio — Beginner-friendly Visual Launcher & Generation Workbench for sfumato-ai/tela."""

from __future__ import annotations

import asyncio
import base64
from collections import deque
import datetime
import hashlib
import importlib
import io
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import shlex
import shutil
import site
import socket
import subprocess
import sys
import threading
import time
import traceback
from typing import Any
from urllib.parse import quote, urlparse
import webbrowser

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import requests

from studio.model_registry import (
    MODEL_CATALOG,
    flatten_subfolders_with_hardlinks,
    scan_models_directory,
)
from studio.h3_prompt_format import (
    ensure_visual_purity,
    format_h3_ref_prompt_auto,
    has_cjk_outside_dialogue,
    validate_h3_prompt,
)

STUDIO_DIR = Path(__file__).resolve().parent
ROOT_DIR = STUDIO_DIR.parent
BIN_DIR = ROOT_DIR / "bin"
TELA_EXE = BIN_DIR / ("tela.exe" if os.name == "nt" else "tela")
OUTPUT_DIR = ROOT_DIR / "outputs"
CONFIG_FILE = ROOT_DIR / "studio_config.json"
WORKFLOWS_FILE = ROOT_DIR / "workflows.json"


def load_workflows() -> dict[str, Any]:
    """读取命名工作流预设注册表（workflows.json）。文件不存在时返回空表。"""
    fallback: dict[str, Any] = {"version": 1, "workflows": {}}
    if not WORKFLOWS_FILE.is_file():
        return fallback
    try:
        data = json.loads(WORKFLOWS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("workflows"), dict):
            return data
    except Exception:
        pass
    return fallback


def save_workflows(data: dict[str, Any]) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("workflows"), dict):
        raise ValueError("workflows 结构无效")
    tmp = WORKFLOWS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(WORKFLOWS_FILE)

# 本机 UI 状态缓存：刻意放在包体目录之外（与 Tela-H3-Studio 同级），
# 这样打包/上传 GitHub 时不会把个人素材路径与提示词带出去；也不落在 C 盘。
# 路径跟随安装盘符（如 E:\App\Tela-H3-Studio -> E:\App\.tela-studio-userdata）。
USERDATA_DIR = ROOT_DIR.parent / ".tela-studio-userdata"
UI_STATE_FILE = USERDATA_DIR / "ui-state.json"


def _machine_fingerprint() -> str:
    """本机指纹：仅同一台机器 + 同一 Windows 用户才认可缓存，他人拿到文件也不会加载。"""
    seed = "|".join([
        os.environ.get("COMPUTERNAME", ""),
        os.environ.get("USERNAME", ""),
        str(ROOT_DIR),
    ])
    return hashlib.sha256(seed.encode("utf-8", "ignore")).hexdigest()[:24]

BIN_DIR.mkdir(parents=True, exist_ok=True)
for sub in ("images", "videos", "swaps", "uploads", "cache"):
    (OUTPUT_DIR / sub).mkdir(parents=True, exist_ok=True)

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\].*?(?:\x07|\x1b\\)")
HUD_UP_RE = re.compile(r"\x1b\[(\d+)A")
HUD_HIDE_CURSOR = "\x1b[?25l"
HUD_SHOW_CURSOR = "\x1b[?25h"
HUD_EL = "\x1b[K"


def load_config() -> dict[str, Any]:
    default_models = os.environ.get("TELA_MODELS") or os.environ.get("H3_MODELS") or ""
    cfg: dict[str, Any] = {
        "onboarding_done": False,
        "user_mode": "",
        "models_dir": default_models,
        "vram_policy": "auto",  # auto | quality | speed | low_vram
        "llm_api_base": "",
        "llm_api_key": "",
        "llm_model": "deepseek-chat",
        "llm_auto_analyze": True,
    }
    if CONFIG_FILE.is_file():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


def refresh_windows_path() -> None:
    """Reloads User + Machine PATH from Windows Registry so newly installed tools (ffmpeg) work immediately."""
    if os.name != "nt":
        return
    try:
        import winreg  # type: ignore

        parts: list[str] = []
        for root, subkey in (
            (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, r"Environment"),
        ):
            try:
                with winreg.OpenKey(root, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, "Path")
                    if val:
                        parts.append(os.path.expandvars(str(val)))
            except OSError:
                pass
        if parts:
            os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.pathsep.join(parts)
            inject_nvidia_cuda_paths()
    except Exception:
        pass


def set_persistent_env_models(models_dir: str) -> None:
    os.environ["TELA_MODELS"] = models_dir
    if os.name == "nt":
        try:
            import winreg  # type: ignore

            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Environment") as key:
                winreg.SetValueEx(key, "TELA_MODELS", 0, winreg.REG_SZ, models_dir)
        except Exception:
            pass


def find_tool(name: str) -> str:
    exe_name = f"{name}.exe" if os.name == "nt" else name
    local_bin = BIN_DIR / exe_name
    if local_bin.is_file():
        return str(local_bin)
    found = shutil.which(name)
    if found:
        return found
    refresh_windows_path()
    found = shutil.which(name)
    if found:
        return found
    # 兜底：搜索本机常见 AI/剪辑工具自带的可执行文件目录（LibTV / ComfyUI 便携版）
    if os.name == "nt" and name in ("ffmpeg", "ffprobe"):
        roots = [Path("E:/App"), Path("C:/Program Files"), Path("D:/")]
        for root in roots:
            if not root.is_dir():
                continue
            try:
                hits = sorted(root.glob(f"**/{exe_name}"), key=lambda p: len(p.parts))
            except OSError:
                continue
            if hits:
                return str(hits[0])
    return ""


REQUIRED_CUDA_DLLS = ("cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll")


def discover_nvidia_cuda_bin_dirs() -> list[Path]:
    """Discovers unmodified official NVIDIA CUDA 12 runtime directories (pip packages & CUDA Toolkit)."""
    if os.name != "nt":
        return []
    found: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        if p.is_dir():
            key = str(p.resolve()).lower()
            if key not in seen:
                seen.add(key)
                found.append(p)

    site_roots: list[Path] = []
    try:
        for sp in site.getsitepackages():
            site_roots.append(Path(sp))
    except Exception:
        pass
    try:
        usp = site.getusersitepackages()
        if usp:
            site_roots.append(Path(usp))
    except Exception:
        pass
    for sp in sys.path:
        if sp:
            site_roots.append(Path(sp))

    cfg_models = load_config().get("models_dir", "")
    if cfg_models:
        mp = Path(cfg_models)
        site_roots.extend([
            mp.parent.parent / "python_embeded" / "Lib" / "site-packages",
            mp.parent / "venv" / "Lib" / "site-packages",
        ])

    for root in site_roots:
        for rel in (
            Path("nvidia") / "cuda_runtime" / "bin",
            Path("nvidia") / "cublas" / "bin",
            Path("torch") / "lib",
        ):
            _add(root / rel)

    cuda_root = Path(r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA")
    if cuda_root.is_dir():
        for ver_dir in sorted(cuda_root.glob("v12.*"), reverse=True):
            _add(ver_dir / "bin")

    return found


def inject_nvidia_cuda_paths() -> list[Path]:
    """Prepends discovered official CUDA 12 runtime bin dirs to process PATH (no DLL copying)."""
    dirs = discover_nvidia_cuda_bin_dirs()
    if not dirs:
        return []
    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    cur_norm = {p.rstrip("\\/").lower() for p in cur_parts}
    to_prepend = [str(d) for d in dirs if str(d).rstrip("\\/").lower() not in cur_norm]
    if to_prepend:
        os.environ["PATH"] = os.pathsep.join(to_prepend + cur_parts)
    return dirs


def check_cuda_runtime_details() -> dict[str, Any]:
    if os.name != "nt":
        return {"ok": True, "missing_dlls": []}
    inject_nvidia_cuda_paths()
    path_dirs = [Path(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    missing: list[str] = []
    for dll_name in REQUIRED_CUDA_DLLS:
        if (BIN_DIR / dll_name).is_file():
            continue
        if any((d / dll_name).is_file() for d in path_dirs):
            continue
        missing.append(dll_name)
    return {"ok": len(missing) == 0, "missing_dlls": missing}


def check_cublas_installed() -> bool:
    return bool(check_cuda_runtime_details()["ok"])


def inspect_nvidia_driver() -> dict[str, Any]:
    res: dict[str, Any] = {
        "has_gpu": False,
        "gpu_name": "",
        "driver_version": "",
        "vram_total_gb": 0.0,
        "driver_ok": True,
        "message": "待检测",
    }
    if os.name != "nt":
        return res
    smi = shutil.which("nvidia-smi")
    if not smi:
        sys32_smi = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        if sys32_smi.is_file():
            smi = str(sys32_smi)
    if not smi:
        res["driver_ok"] = False
        res["message"] = "未检测到 NVIDIA 显卡驱动 (请先安装 NVIDIA 官方显卡驱动)"
        return res
    try:
        proc = subprocess.run(
            [smi, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        first_line = (proc.stdout or "").strip().splitlines()[0] if (proc.stdout or "").strip() else ""
        parts = [x.strip() for x in first_line.split(",")]
        if len(parts) >= 3:
            res["has_gpu"] = True
            res["gpu_name"] = parts[0]
            res["driver_version"] = parts[1]
            res["vram_total_gb"] = round(float(parts[2]) / 1024.0, 1)
            major = int(parts[1].split(".")[0])
            if major < 525:
                res["driver_ok"] = False
                res["message"] = f"当前驱动 {parts[1]} 过旧，需升级至 550+ 新版驱动以支持 CUDA 12"
            else:
                res["driver_ok"] = True
                res["message"] = f"{parts[0]} ({res['vram_total_gb']:.0f}GB) · 驱动 {parts[1]}"
    except Exception as exc:
        res["message"] = f"驱动读取提示: {exc}"
    return res


def get_host_ram_gb() -> float:
    if os.name == "nt":
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(stat)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024**3), 1)
        except Exception:
            pass
    else:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return round((pages * page_size) / (1024**3), 1)
        except Exception:
            pass
    return 0.0


def compute_vram_budget_flags(vram_total_gb: float, vram_policy: str) -> list[str]:
    """Computes exact --vram-budget and --qkv-chunk flags for RTX 30/40/50 6GB~24GB+ GPUs."""
    if vram_policy == "low_vram":
        return ["--vram-budget", "6gb", "--qkv-chunk", "auto"]
    if vram_total_gb <= 0:
        return ["--qkv-chunk", "auto"]
    if vram_total_gb <= 8.8:
        # 6GB ~ 8GB cards (RTX 3060 8G, 3070, 4060 8G, etc.)
        return ["--vram-budget", "6gb", "--qkv-chunk", "auto"]
    if vram_total_gb <= 13.0:
        # 10GB ~ 12GB cards (RTX 3080 10G, 3060 12G, 4070 12G, etc.)
        return ["--vram-budget", "10gb", "--qkv-chunk", "auto"]
    if vram_total_gb <= 17.5:
        # 16GB cards (RTX 4060Ti 16G, 4080 16G, 5070Ti 16G — W4A8 Ref2VA peaks at 17.1 GiB without budget!)
        return ["--vram-budget", "14gb", "--qkv-chunk", "auto"]
    return ["--qkv-chunk", "auto"]


def list_windows_drives() -> list[dict[str, Any]]:
    drives: list[dict[str, Any]] = []
    if os.name == "nt":
        for letter in "CDEFGHIJ":
            root = Path(f"{letter}:\\")
            if root.exists():
                try:
                    usage = shutil.disk_usage(str(root))
                    drives.append({
                        "drive": f"{letter}:",
                        "default_dir": f"{letter}:\\Tela_Models",
                        "free_gb": round(usage.free / (1024**3), 1),
                        "total_gb": round(usage.total / (1024**3), 1),
                    })
                except OSError:
                    pass
    else:
        usage = shutil.disk_usage(str(ROOT_DIR))
        drives.append({
            "drive": "/",
            "default_dir": str(ROOT_DIR / "models"),
            "free_gb": round(usage.free / (1024**3), 1),
            "total_gb": round(usage.total / (1024**3), 1),
        })
    return drives


def vram_snapshot_lines() -> list[str]:
    """失败时抓一张显存快照：总量/已用 + 占用最多的进程名。WDDM 下 nvidia-smi 每进程显示 N/A，
    必须靠 Windows 性能计数器 \\GPU Process Memory(*)\\Dedicated Usage 才能拿到真实逐进程占用。"""
    lines: list[str] = []
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5,
        )
        if r.returncode == 0 and r.stdout.strip():
            first = r.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            if len(parts) >= 2:
                lines.append(f"显存占用：{parts[0]} MiB / {parts[1]} MiB 已用")
    except Exception:
        pass
    # 逐进程真实显存（Windows 性能计数器）
    try:
        ps = (
            "$c=Get-Counter '\\GPU Process Memory(*)\\Dedicated Usage' -EA SilentlyContinue; "
            "$rows=foreach($s in $c.CounterSamples){$v=$s.CookedValue; if($v -gt 524288){"
            "$procId=[regex]::Match($s.InstanceName,'pid_(\\d+)').Groups[1].Value;"
            "[pscustomobject]@{ProcId=$procId;MB=[math]::Round($v/1MB,1)}}}; "
            "$rows | Sort-Object MB -Descending | Select-Object -First 8 | ForEach-Object {"
            "$n=(Get-Process -Id $_.ProcId -EA SilentlyContinue).ProcessName; "
            "\"$n (PID $($_.ProcId)): $($_.MB) MB\"}"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        top = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
        if top:
            lines.append("占用显存进程 TOP8（Windows 性能计数器实测）：")
            lines.extend(f"  - {x}" for x in top)
    except Exception as exc:
        lines.append(f"  [逐进程显存读取失败：{exc}]")
    return lines


def _cpu_usage_percent() -> float:
    """毫秒级 CPU 占用：直接调 Windows GetSystemTimes 两次采样算差值，不启动 PowerShell。"""
    if os.name != "nt":
        try:
            import psutil  # type: ignore
            return round(psutil.cpu_percent(interval=0.1), 1)
        except Exception:
            return 0.0
    try:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        def to_int(ft: FILETIME) -> int:
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

        def sample() -> tuple[int, int]:
            idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
            ok = ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            )
            if not ok:
                return (0, 0)
            # kernel 时间已含 idle；total = kernel + user
            return (to_int(idle), to_int(kernel) + to_int(user))

        i0, t0 = sample()
        if not t0:
            return 0.0
        time.sleep(0.15)
        i1, t1 = sample()
        dt = t1 - t0
        if dt <= 0:
            return 0.0
        pct = (1.0 - (i1 - i0) / dt) * 100.0
        return round(max(0.0, min(100.0, pct)), 1)
    except Exception:
        return 0.0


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


# ==============================================================================
# Global Task Runner & Live Log Broadcaster (Single GPU Serial Queue)
# ==============================================================================
DEBUG_LOG_FILE = OUTPUT_DIR / "latest_debug.log"


def _parse_run_params(history_lines: list[str]) -> dict[str, Any]:
    """从本次任务的日志行解析真实执行参数：seed / steps / lora。"""
    out: dict[str, Any] = {}
    seed = ""
    steps = ""
    lora = ""
    checkpoint = ""
    for ln in history_lines or []:
        m = re.search(r"--checkpoint\s+(\S+)", ln)
        if m:
            checkpoint = m.group(1)
        m = re.search(r"--seed\s+(-?\d+)", ln)
        if m:
            seed = m.group(1)
        for mm in re.finditer(r"--lora\s+(\S+)", ln):
            v = mm.group(1)
            if v.lower() != "none":
                lora = v
        m = re.search(r"--steps\s+(\d+)", ln)
        if m:
            steps = m.group(1)
        m = re.search(r"done\s+(\d+)\s*/\s*(\d+)", ln)
        if m:
            steps = m.group(2)
    if seed:
        out["seed"] = seed
    if steps:
        out["steps"] = steps
    if lora:
        out["lora"] = lora
    if checkpoint:
        out["checkpoint"] = checkpoint
    return out


def _save_generated_meta(result: dict[str, Any] | None, started_at: float, elapsed: float) -> None:
    """把生成耗时/开始时间写到成品旁 sidecar（同名 .meta.json），供作品详情读取。"""
    if not isinstance(result, dict):
        return
    url = result.get("url") or ""
    name = result.get("name") or ""
    if not url.startswith("/outputs/") or not name:
        return
    rel = url[len("/outputs/"):]
    target = OUTPUT_DIR / rel
    if not target.is_file():
        return
    try:
        meta = {
            "name": name,
            "kind": result.get("kind", ""),
            "start_time_str": datetime.datetime.fromtimestamp(started_at).strftime("%Y - %m - %d  %H:%M") if started_at else "",
            "gen_seconds": round(float(elapsed), 1),
            "size": result.get("size", ""),
            "model": result.get("model", ""),
            "duration": result.get("duration", 0),
            "ratio": result.get("ratio", ""),
            "prompt": result.get("prompt", ""),
            "seed": result.get("seed", ""),
            "steps": result.get("steps", ""),
            "lora": result.get("lora", ""),
        }
        target.with_suffix(target.suffix + ".meta.json").write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 引擎进度解析：把 tela 的 HUD / 状态行文本转成 0-99 的数值百分比。
# tela 引擎是 TUI 子进程，进度信息藏在 ANSI HUD 里（阶段名 + 方块进度条、
# "done N/M" 步数、显式 "N%"）。原先只被当成 progress_text 文本展示，
# 任务队列进度条拿不到数值，所以永远显示 0% / 100%。这里统一解析成数值。
# ---------------------------------------------------------------------------
# 阶段 → 其在整条生成流水线中的进度区间（encode → DiT 推理 → decode → 落盘）
_PROGRESS_STAGE_RANGES: dict[str, tuple[int, int]] = {
    "load": (4, 12), "loading": (4, 12), "model": (4, 12), "calibrate": (4, 12),
    "encode": (12, 34), "text": (12, 34), "prompt": (12, 34),
    "dit": (34, 70), "compute": (34, 70), "denoise": (34, 70),
    "step": (34, 70), "steps": (34, 70), "sampling": (34, 70),
    "decode": (70, 96), "vae": (70, 96),
    "save": (96, 99), "saved": (96, 99), "done": (96, 99),
}
_PROGRESS_STEP_RE = re.compile(r"\b(?:done|step|steps|iter|iteration)\s+(\d+)\s*/\s*(\d+)\b", re.I)
_PROGRESS_PCT_RE = re.compile(r"\b(\d{1,3})\s*%")
_PROGRESS_BLOCK_RE = re.compile(r"[█▓▒░]+")
_PROGRESS_BLOCK_WEIGHT = {"█": 1.0, "▓": 0.7, "▒": 0.4, "░": 0.0}


def _parse_tela_progress(text: str) -> tuple[int, str]:
    """解析 tela 引擎的一行输出，返回 (0-99 百分比, 阶段名)。无有效信号返回 (0, '')。

    信号优先级（可靠性从高到低）：
      1. "done 1/2" / "step 3/8" 步数 → 映射到 DiT 推理区间
      2. 阶段名 + 方块进度条（"decode █████▓▒░"）→ 映射到该阶段区间
      3. 显式百分比（"68%"）
      4. 仅阶段名（"encode..."）→ 取该阶段起点，保证进度不卡在 0
    """
    if not text:
        return 0, ""
    plain = ANSI_RE.sub("", text).replace("▀", "").strip()
    if not plain:
        return 0, ""
    low = plain.lower()

    # 1) 步数最可靠：done 1/2 → DiT 区间中点
    m = _PROGRESS_STEP_RE.search(plain)
    if m:
        cur, tot = int(m.group(1)), int(m.group(2))
        if tot > 0:
            lo, hi = _PROGRESS_STAGE_RANGES["dit"]
            return max(0, min(99, int(lo + min(1.0, cur / tot) * (hi - lo)))), "推理"

    # 2) 阶段 + 方块进度条（真实进度条至少 8 格，排除标题里的装饰性 "░▒▓█"）
    block = _PROGRESS_BLOCK_RE.search(plain)
    if block and len(block.group(0)) >= 8:
        chars = block.group(0)
        filled = sum(_PROGRESS_BLOCK_WEIGHT.get(c, 0.0) for c in chars) / len(chars)
        stage = next((s for s in _PROGRESS_STAGE_RANGES if re.search(rf"\b{s}\b", low)), "")
        if stage:
            lo, hi = _PROGRESS_STAGE_RANGES[stage]
            return max(0, min(99, int(lo + filled * (hi - lo)))), stage
        return max(0, min(99, int(filled * 100))), ""

    # 3) 显式百分比
    m = _PROGRESS_PCT_RE.search(plain)
    if m:
        return max(0, min(99, int(m.group(1)))), ""

    # 4) 仅阶段名 → 阶段起点
    stage = next((s for s in _PROGRESS_STAGE_RANGES if re.search(rf"\b{s}\b", low)), "")
    if stage:
        return _PROGRESS_STAGE_RANGES[stage][0], stage
    return 0, ""


class TaskManager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.task_type = ""
        self.title = ""
        self.progress_text = ""
        self.last_result: dict[str, Any] | None = None
        self.last_error: str = ""
        self.proc: subprocess.Popen[str] | None = None
        self.cancel_flag = False
        self.history: deque[str] = deque(maxlen=2000)
        self._raw_tail: deque[str] = deque(maxlen=80)   # 引擎原始输出尾部（含被 HUD 吞掉的行），失败时落日志
        self.hud_lines: list[str] = []
        self.hud_status: str = ""
        self.subscribers: list[queue.Queue[dict[str, Any]]] = []
        self.started_at: float = 0.0          # 任务触发时刻（点击生成那一刻）
        self.last_elapsed_sec: float = 0.0    # 从触发到成品完成的总耗时（秒）
        # ---- 批量队列：单 GPU 串行，当前任务结束后自动 pump 下一个 ----
        self.pending: deque[dict[str, Any]] = deque()   # 待执行任务队列
        self.batch_state: dict[str, Any] | None = None  # 当前批次状态
        self.batch_history: dict[str, dict[str, Any]] = {}  # batch_id -> 状态快照
        self._active_batch_job: str = ""                 # 当前正在执行的 batch job id
        self._batch_lock = threading.RLock()             # 批次状态专用锁（可重入）
        self._job_seq: int = 0                           # 全局单调递增任务序号，保证任务 ID 绝对唯一
        self._issued_ids: set[str] = set()               # 已发放过的任务 ID（含历史），用于兜底去重

    def _new_job_id(self) -> str:
        """生成全局唯一任务 ID：Q<时分秒微秒>_<递增序号>。

        不用「批次号+秒级时间戳+序号」是因为同一秒内对同一任务连续重试会生成重复 ID，
        导致停止单任务时按 ID 匹配误伤其他同 ID 任务。这里用实例级递增序号保证唯一。
        """
        with self._batch_lock:
            self._job_seq += 1
            while True:
                stamp = datetime.datetime.now().strftime("%H%M%S%f")[:12]
                jid = f"Q{stamp}_{self._job_seq:06d}"
                if jid not in self._issued_ids:
                    self._issued_ids.add(jid)
                    return jid

    def _remember_ids(self, ids: list[str]) -> None:
        """把已存在的历史任务 ID 登记进已发放集合，避免新任务 ID 与之冲突。"""
        with self._batch_lock:
            self._issued_ids.update(i for i in ids if i)

    def _set_job_progress(self, pct: int, stage: str = "") -> None:
        """把解析出的引擎进度写入当前活跃任务（单调递增，只改内存不落盘）。

        前端轮询 /api/batch/status 读的是内存状态；进度是瞬时信息，重启后无意义，
        因此不写盘，避免高频 IO 拖慢引擎输出流的读取。
        """
        jid = self._active_batch_job
        if not jid or not self.batch_state:
            return
        with self._batch_lock:
            for it in self.batch_state.get("items", []):
                if it.get("id") != jid or it.get("status") != "running":
                    continue
                pct = max(0, min(99, int(pct)))
                if pct > int(it.get("progress") or 0):
                    it["progress"] = pct
                    if stage:
                        it["progress_stage"] = stage
                return

    def _broadcast(self, payload: dict[str, Any]) -> None:
        for q in list(self.subscribers):
            try:
                q.put_nowait(payload)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(payload)
                except Exception:
                    pass

    def _log_vram_snapshot(self) -> None:
        """任务失败时把当时的显存占用写进日志，直接定位是谁抢了显存。"""
        try:
            for ln in vram_snapshot_lines():
                self.log(f"[显存快照] {ln}")
        except Exception:
            pass

    def update_hud(self, lines: list[str]) -> None:
        self.hud_lines = list(lines)
        # Extract the stage/progress line (usually contains step / encode / decode / calibrate / done) for top banner
        best_pct, best_stage = 0, ""
        banner_set = False
        for raw_ln in lines:
            plain = ANSI_RE.sub("", raw_ln).replace("▀", "").strip()
            if not plain:
                continue
            # 关键：tela 的 OOM / preflight 错误也混在 HUD 行里，必须落日志
            low = plain.lower()
            if any(k in low for k in ("out of memory", "preflight", "tela: gpu", "insufficient", "no vram", "oom", "vram", "top processes")):
                if plain not in self._raw_tail:
                    self._raw_tail.append(plain)
                    self.log(plain)
            if not banner_set and any(k in plain for k in ("step ", "encode", "decode", "calibrate", "done ", "loading")):
                self.progress_text = plain[:140]
                banner_set = True
            # 同一屏 HUD 可能同时含已完成阶段（满格）与当前阶段（部分填充），
            # 取最大进度值，保证进度只前进不倒退。
            pct, stage = _parse_tela_progress(plain)
            if pct > best_pct:
                best_pct, best_stage = pct, stage
        if best_pct:
            self._set_job_progress(best_pct, best_stage)
        self._broadcast({"hud_lines": self.hud_lines})

    def update_hud_status(self, raw_line: str) -> None:
        self.hud_status = raw_line
        plain = ANSI_RE.sub("", raw_line).strip()
        if plain:
            self.progress_text = plain[:140]
            # 关键：tela 把 OOM / preflight 错误也走 HUD 状态行，必须落日志（去重避免刷屏）
            low = plain.lower()
            if any(k in low for k in ("out of memory", "preflight", "tela: gpu", "insufficient", "no vram", "oom")):
                if plain not in self._raw_tail:
                    self._raw_tail.append(plain)
                    self.log(plain)
            pct, stage = _parse_tela_progress(plain)
            if pct:
                self._set_job_progress(pct, stage)
        self._broadcast({"hud_status": self.hud_status})

    def log(self, msg: str, is_progress_cr: bool = False, preserve_ansi: bool = False) -> None:
        clean = ANSI_RE.sub("", msg).rstrip("\r\n")
        if not clean.strip():
            return
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        prefix = f"[{ts}] [进度] " if is_progress_cr else f"[{ts}] "
        line = f"{prefix}{clean}"
        self.history.append(line)
        self.progress_text = clean[:140]
        # 回车覆盖的进度行常带 "N%" / "done N/M"，解析成数值供队列进度条显示
        pct, stage = _parse_tela_progress(clean)
        if pct:
            self._set_job_progress(pct, stage)
        try:
            with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                lf.write(line + "\n")
        except OSError:
            pass
        payload: dict[str, Any] = {"line": line}
        if preserve_ansi and "\x1b[" in msg:
            payload["ansi"] = f"{prefix}{msg.rstrip(chr(13) + chr(10))}"
        self._broadcast(payload)

    def _register_single_batch(self, title: str, entry: dict[str, Any]) -> None:
        """把一次单任务生成包装成单条目批次写入 batch_state。

        调用时已持有 self.lock。这样 MCP / 本地触发的单次生成也能在
        「当前队列」实时显示进度，完成后归档到「历史任务」。
        """
        with self._batch_lock:
            jid = self._new_job_id()
            bid = datetime.datetime.now().strftime("B%m%d_%H%M%S") + f"_{os.getpid() % 1000:03d}"
            item = {
                "id": jid, "index": 1,
                "label": entry.get("label") or title,
                "kind": entry.get("kind", "video"),
                "source": entry.get("source", "local"),
                "status": "running",
                "payload": entry.get("payload", {}),
                "params": entry.get("params", {}),
                "started_at": time.time(), "progress": 0,
                "progress_stage": "启动中",
            }
            st = {
                "batch_id": bid, "status": "running", "on_error": "continue",
                "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": "", "items": [item], "single_task": True,
            }
            self.batch_state = st
            self._active_batch_job = jid
            self._save_batch_state()

    def start_task(self, task_type: str, title: str, target_fn, *args, queue_entry: dict | None = None) -> None:
        with self.lock:
            if self.running:
                raise HTTPException(status_code=409, detail=f"当前正在执行任务：{self.title}，请等待完成或先点击停止。")
            self.running = True
            self.task_type = task_type
            self.title = title
            self.started_at = time.time()
            self.last_elapsed_sec = 0.0
            self.progress_text = "正在启动..."
            self.last_error = ""
            self.last_result = None
            self.cancel_flag = False
            self.history.clear()
            self._raw_tail.clear()
            self.hud_lines = []
            self.hud_status = ""
            self._broadcast({"clear_hud": True})
            try:
                DEBUG_LOG_FILE.write_text(
                    f"=== Tela Studio Debug Log ({datetime.datetime.now().isoformat()}) ===\n",
                    encoding="utf-8",
                )
            except OSError:
                pass
            # 生成类单任务登记进队列（MCP / 本地单次生成都可见）
            if queue_entry is not None and task_type == "generate":
                self._register_single_batch(title, queue_entry)

        def wrapper() -> None:
            self.log(f"▶ 开始任务：{title} (类型={task_type})")
            self.log(f"[调试信息] Python={sys.executable} | 工作目录={ROOT_DIR}")
            # seed=-1 表示随机：在提交前确定一个真实种子并回写请求，
            # 这样引擎用确定值渲染、日志与作品元数据也能记录到真实 seed（而非 -1）。
            resolved_seed = None
            try:
                _req0 = args[0] if args else None
                if _req0 is not None and getattr(_req0, "seed", None) == -1:
                    import random as _rnd
                    resolved_seed = _rnd.randint(1, 2_147_483_647)
                    _req0.seed = resolved_seed
                    self.log(f"🎲 随机种子已确定：{resolved_seed}")
            except Exception:
                pass
            try:
                res = target_fn(*args)
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    self.log("⏹ 任务已由用户手动取消。")
                else:
                    # 从触发点击到成品完成的总耗时（写入结果供详情展示）
                    self.last_elapsed_sec = round(time.time() - self.started_at, 1) if self.started_at else 0.0
                    self.log(f"⏱ 本次生成总耗时：{self.last_elapsed_sec} 秒（从点击触发到成品完成）")
                    self.last_result = res or {"ok": True}
                    if isinstance(self.last_result, dict):
                        self.last_result["gen_seconds"] = self.last_elapsed_sec
                        self.last_result["start_time_str"] = datetime.datetime.fromtimestamp(self.started_at).strftime("%Y - %m - %d  %H:%M") if self.started_at else ""
                        # 从本次请求参数提取真实数据，供作品详情切换时各作品显示各自的规格/参数
                        req = args[0] if args else None
                        if req is not None:
                            ck = getattr(req, "checkpoint", "auto")
                            self.last_result["model"] = ck if ck and ck != "auto" else ""
                            sz = getattr(req, "size", "") or self.last_result.get("size", "")
                            self.last_result["size"] = sz
                            secs = getattr(req, "seconds", 0)
                            if secs:
                                self.last_result["duration"] = secs
                            if getattr(req, "aspect", ""):
                                self.last_result["ratio"] = req.aspect
                            # 优先用 worker 实际提交给引擎的提示词（可能已按 H3 六段规范格式化），
                            # 让作品详情展示真正的规范提示词，而不是用户原始自由格式输入。
                            self.last_result["prompt"] = (
                                self.last_result.get("prompt")
                                or getattr(req, "prompt", "")
                                or ""
                            )
                            # 用户显式 seed/steps 优先（seed 已在提交前把 -1 替换为确定值）
                            if getattr(req, "seed", None) not in (None, "", -1):
                                self.last_result["seed"] = req.seed
                            if getattr(req, "steps", None):
                                self.last_result["steps"] = req.steps
                            if getattr(req, "lora", "") and req.lora not in ("auto", "none"):
                                self.last_result["lora"] = req.lora
                    # 从本次任务日志里解析真实执行的 checkpoint / seed / steps / lora（覆盖 auto 情况）
                    try:
                        # HUD 状态行（如 done 6/6 = 真实采样步数）只写进 debug 文件、不进 history，
                        # 必须把日志文件的行一并纳入解析，否则 steps 恒为空。
                        _log_lines = []
                        try:
                            with open(DEBUG_LOG_FILE, "r", encoding="utf-8", errors="replace") as _lf:
                                _log_lines = _lf.read().splitlines()
                        except Exception:
                            pass
                        run_params = _parse_run_params(list(self.history) + _log_lines)
                        for k in ("seed", "steps", "lora"):
                            if run_params.get(k) not in (None, "", -1):
                                self.last_result[k] = run_params[k]
                        # 主模型名：用引擎实际执行的 checkpoint（去 .safetensors 后缀），不再写死 MiniMax H3
                        if run_params.get("checkpoint"):
                            self.last_result["model"] = Path(run_params["checkpoint"]).name.replace(".safetensors", "")
                        # seed：随机时提交前已确定真实值，日志解析到的 -1 不覆盖
                        if resolved_seed is not None and str(self.last_result.get("seed", "")) in ("", "-1"):
                            self.last_result["seed"] = resolved_seed
                    except Exception:
                        pass
                    # 把耗时/开始时间/规格参数持久化到作品旁 sidecar，供 gallery 详情读取
                    _save_generated_meta(self.last_result, self.started_at, self.last_elapsed_sec)
                    self.log(f"✅ 任务全部完成：{title}")
            except RuntimeError as exc:
                self.last_error = str(exc)
                self.log(f"❌ 任务未完成：{exc}")
                self._log_vram_snapshot()
            except Exception as exc:
                self.last_error = str(exc)
                self.log(f"❌ 程序内部异常：{exc}")
                self._log_vram_snapshot()
                for tb_line in traceback.format_exc().splitlines():
                    if tb_line.strip():
                        self.log(f"  [Traceback] {tb_line}")
            finally:
                with self.lock:
                    self.proc = None
                    self.running = False
                # 单任务批次：把最终结果回填到当前队列条目并落盘归档
                with self._batch_lock:
                    st = self.batch_state
                    jid = self._active_batch_job
                    if st and jid and st.get("single_task"):
                        for it in st.get("items", []):
                            if it.get("id") != jid:
                                continue
                            it["status"] = "cancelled" if self.cancel_flag else ("done" if not self.last_error else "failed")
                            it["finished_at"] = time.time()
                            it["elapsed"] = self.last_elapsed_sec
                            it["result"] = self.last_result
                            it["error"] = self.last_error
                            it["progress"] = 100 if it.get("status") == "done" else int(it.get("progress") or 0)
                            if it.get("status") == "done":
                                it["progress_stage"] = "完成"
                            break
                        self._active_batch_job = ""
                        self._save_batch_state()
                # 单卡串行队列：本任务结束后自动启动队列里的下一个
                self._pump_batch()

        threading.Thread(target=wrapper, daemon=True).start()

    # ---- 批量队列核心 -------------------------------------------------
    def _save_batch_state(self) -> None:
        """把当前批次状态落盘，供中台重启后查询。"""
        with self._batch_lock:
            st = self.batch_state
            if not st:
                return
            self.batch_history[st["batch_id"]] = st
            try:
                BATCH_DIR.mkdir(parents=True, exist_ok=True)
                (BATCH_DIR / f"{st['batch_id']}.json").write_text(
                    json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8"
                )
            except OSError:
                pass

    def _load_batch_state_from_disk(self, batch_id: str) -> dict[str, Any] | None:
        """从 outputs/batches/{batch_id}.json 读取历史批次快照（重启后仍可用）。"""
        if not batch_id:
            return None
        # 防目录穿越：只接受纯文件名
        if "/" in batch_id or "\\" in batch_id or ".." in batch_id:
            return None
        p = BATCH_DIR / f"{batch_id}.json"
        if not p.is_file():
            return None
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            return st if isinstance(st, dict) else None
        except (OSError, ValueError):
            return None

    def _load_batch_history_from_disk(self) -> int:
        """启动时把所有落盘批次灌进内存历史（含重启前的最后一次快照）。返回载入条数。"""
        if not BATCH_DIR.is_dir():
            return 0
        n = 0
        with self._batch_lock:
            for p in BATCH_DIR.glob("*.json"):
                try:
                    st = json.loads(p.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(st, dict):
                    continue
                bid = str(st.get("batch_id") or p.stem)
                # 当前正在执行的批次由 _save_batch_state 负责，不覆盖
                if bid == (self.batch_state or {}).get("batch_id", ""):
                    continue
                self.batch_history[bid] = st
                # 登记历史任务 ID，避免新生成的 Q 系列 ID 与旧数据撞号
                self._remember_ids([str(it.get("id", "")) for it in st.get("items", [])])
                n += 1
        return n

    def _pump_batch(self) -> None:
        """从队列取下一个任务提交。只在中台空闲时调用，保证单 GPU 串行。"""
        while True:
            with self.lock:
                if self.running:
                    return
                if not self.pending:
                    # 队列清空：标记批次结束（拼接任务已在队列里执行完）
                    with self._batch_lock:
                        st = self.batch_state
                        if st and st.get("status") == "running":
                            st["status"] = "done"
                            st["finished_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            self._save_batch_state()
                    return
                job = self.pending.popleft()
                if not job.get("cancelled"):
                    break
            # 跳过已取消的，继续取
        with self.lock:
            self.running = True
            self.task_type = "generate"
            self.title = f"批量任务 {job.get('index', '?')} · {job.get('label') or '未命名'}"
            self.started_at = time.time()
            self.last_elapsed_sec = 0.0
            self.progress_text = "正在启动..."
            self.last_error = ""
            self.last_result = None
            self.cancel_flag = False
            self.history.clear()
            self._raw_tail.clear()
            self.hud_lines = []
            self.hud_status = ""
            self._broadcast({"clear_hud": True})
            self._active_batch_job = job.get("id", "")
        # 用同一套生成 worker，不复制生成逻辑
        threading.Thread(target=self._batch_job_worker, args=(job,), daemon=True).start()

    def _batch_job_worker(self, job: dict[str, Any]) -> None:
        """包装批量任务：设置当前 job 状态 → 复用真实生成流程 → 记录结果 → pump 下一个。"""
        jid = job.get("id", "")
        with self._batch_lock:
            if self.batch_state:
                for it in self.batch_state.get("items", []):
                    if it.get("id") == jid:
                        it["status"] = "running"
                        it["started_at"] = time.time()
                        it["progress"] = 0
                        it["progress_stage"] = "启动中"
                        break
                self._save_batch_state()
        try:
            # 复用中台正式生成入口的全部逻辑（参数展开/提示词转换/中文拦截/引擎调用）
            result = _run_batch_generation(job)
            with self.lock:
                if self.cancel_flag:
                    self.last_error = "任务已手动取消"
                    status = "cancelled"
                else:
                    status = "done"
                    self.last_result = result
                    self.last_elapsed_sec = round(time.time() - self.started_at, 1)
                    if isinstance(result, dict):
                        self.last_result["gen_seconds"] = self.last_elapsed_sec
            self.log(f"✅ 批量任务完成：{job.get('label') or jid}")
        except BatchSkipped as exc:
            with self.lock:
                status = "cancelled" if self.cancel_flag else "failed"
                self.last_error = str(exc)
            self.log(f"❌ 批量任务被拦截：{exc}")
        except Exception as exc:
            with self.lock:
                status = "cancelled" if self.cancel_flag else "failed"
                self.last_error = str(exc)
            self.log(f"❌ 批量任务失败：{exc}")
            for tb_line in traceback.format_exc().splitlines():
                if tb_line.strip():
                    self.log(f"  [Traceback] {tb_line}")
        finally:
            with self._batch_lock:
                if self.batch_state:
                    for it in self.batch_state.get("items", []):
                        if it.get("id") == jid:
                            it["status"] = status
                            it["finished_at"] = time.time()
                            it["elapsed"] = self.last_elapsed_sec
                            it["result"] = self.last_result
                            it["error"] = self.last_error
                            it["progress"] = 100 if status == "done" else int(it.get("progress") or 0)
                            if status == "done":
                                it["progress_stage"] = "完成"
                            break
                self._active_batch_job = ""
                self._save_batch_state()
            with self.lock:
                self.running = False
                self.proc = None
            self._pump_batch()

    def _batch_cancel(self, job_id: str = "") -> dict[str, Any]:
        """取消单个排队任务（job_id）或整批（job_id 为空）。当前运行中的任务走 cancel()。"""
        cancelled: list[str] = []
        with self._batch_lock:
            st = self.batch_state
            if not st:
                return {"ok": False, "message": "当前没有批次"}
            for it in st.get("items", []):
                if it.get("status") not in ("waiting", "queued", "running", "failed", "done", "cancelled"):
                    continue
                if job_id and it.get("id") != job_id:
                    continue
                if it.get("status") in ("done", "failed", "cancelled"):
                    if job_id:
                        # 已完成的任务只标记，不重复排队
                        continue
                    if it.get("status") == "done":
                        continue
                if it.get("id") == self._active_batch_job:
                    self.cancel_flag = True
                    it["status"] = "cancelled"
                    cancelled.append(it["id"])
                    continue
                it["status"] = "cancelled"
                it["cancelled"] = True
                cancelled.append(it["id"])
            # 从 pending 队列移除被取消的任务
            keep = deque()
            while self.pending:
                p = self.pending.popleft()
                if not p.get("cancelled") and p.get("id") not in cancelled:
                    keep.append(p)
            self.pending = keep
            if not job_id:
                st["status"] = "cancelled"
            self._save_batch_state()
        return {"ok": True, "cancelled": cancelled, "batch_id": st.get("batch_id", "")}

    def _batch_retry(self, job_ids: list[str], source: str = "unknown") -> dict[str, Any]:
        """复制指定任务的参数，生成【新任务】重新排队；原任务状态/进度/产物保持不变。
        源任务可来自当前批次，也可来自历史批次（内存或落盘）。"""
        created: list[str] = []
        idset = set(job_ids or [])
        if not idset:
            return {"ok": False, "message": "未指定要重试的任务"}
        with self._batch_lock:
            # 1) 定位源任务：当前批次 → 内存历史 → 磁盘（按 id 前缀猜批次）
            sources: list[dict[str, Any]] = []
            seen: set[str] = set()

            def collect(st: dict[str, Any] | None) -> None:
                if not st:
                    return
                for it in st.get("items", []):
                    iid = str(it.get("id", ""))
                    if iid in idset and iid not in seen:
                        seen.add(iid)
                        sources.append(it)

            collect(self.batch_state)
            for bid, st in sorted(self.batch_history.items(), reverse=True):
                collect(st)
                if len(seen) == len(idset):
                    break
            if len(seen) < len(idset):
                for iid in idset:
                    if iid in seen:
                        continue
                    guess_bid = iid.rsplit("_j", 1)[0] if "_j" in iid else iid.rsplit("_r", 1)[0]
                    collect(self._load_batch_state_from_disk(guess_bid))
            if not sources:
                return {"ok": False, "message": "未找到要重试的任务"}

            # 素材缺失的源任务直接拒绝重试（不生成注定失败的新任务），其余仍可重试
            blocked: list[str] = []
            for src in sources:
                miss = _missing_material_paths(list((src.get("payload") or {}).get("refs") or []))
                if miss:
                    blocked.append(f"{src.get('label') or src.get('id', '')}：" + "；".join(miss))
            if blocked:
                return {"ok": False, "message": "素材缺失，无法重试：" + " | ".join(blocked) + "。请重新上传或在原路径放回文件后再试。"}

            # 2) 目标批次：当前有活动批次就追加，否则新建一个批次承载重试任务
            cur = self.batch_state
            is_active = bool(cur) and (
                cur.get("status") == "running" or bool(self.pending) or bool(self._active_batch_job)
            )
            if is_active:
                target = cur
            else:
                new_bid = datetime.datetime.now().strftime("B%m%d_%H%M%S") + f"_{os.getpid() % 1000:03d}"
                target = {
                    "batch_id": new_bid, "status": "running", "on_error": "continue",
                    "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "finished_at": "", "items": [],
                }
            target_bid = str(target["batch_id"])
            base_idx = max([int(it.get("index", 0) or 0) for it in target.get("items", [])] or [0])
            existing_labels = {str(x.get("label", "")) for x in target.get("items", [])}
            for n, src in enumerate(sources, 1):
                # 全局唯一 ID：同一次/不同次重试、与正在运行的任务都不会撞号
                new_id = self._new_job_id()
                new_index = base_idx + n
                # 深拷贝参数，避免新任务与原任务共享可变对象
                payload = json.loads(json.dumps(src.get("payload", {}), ensure_ascii=False))
                params = json.loads(json.dumps(src.get("params", {}), ensure_ascii=False))
                src_label = str(src.get("label") or f"任务 {src.get('index', n)}")
                # 去掉历史重试后缀再重新编号，避免「xxx·重试·重试」
                base_label = re.sub(r"\s*·\s*重试(?:\s*#\d+)?$", "", src_label)
                candidate = f"{base_label} · 重试"
                retry_seq = 1
                while candidate in existing_labels and retry_seq < 99:
                    retry_seq += 1
                    candidate = f"{base_label} · 重试 #{retry_seq}"
                existing_labels.add(candidate)
                new_entry = {
                    "id": new_id, "index": new_index, "label": candidate,
                    "kind": src.get("kind", "video"), "status": "waiting",
                    "source": source,  # 归给触发本次重试的一方，而非源任务
                    "payload": payload, "params": params,
                    "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "retry_of": src.get("id", ""),
                }
                target.setdefault("items", []).append(new_entry)
                self.pending.append({
                    "id": new_id, "index": new_index, "label": candidate,
                    "kind": new_entry["kind"], "payload": payload, "cancelled": False,
                })
                created.append(new_id)
            target["status"] = "running"
            self.batch_state = target
            self._save_batch_state()
        self._pump_batch()
        return {"ok": True, "retried": created, "new_task_ids": created,
                "batch_id": target_bid, "note": "已复制参数生成新任务排队，原任务未改动"}

    def _batch_delete_item(self, job_id: str, batch_id: str = "") -> dict[str, Any]:
        """从队列/历史批次中移除单个任务记录（不删磁盘上的源文件）。
        batch_id 为空表示当前批次；指定时只操作对应历史批次。"""
        if not job_id:
            return {"ok": False, "message": "未指定任务"}
        with self._batch_lock:
            cur_bid = (self.batch_state or {}).get("batch_id", "")
            is_current = (not batch_id) or (batch_id == cur_bid)
            st = self.batch_state if is_current else self.batch_history.get(batch_id)
            if not st and not is_current:
                st = self._load_batch_state_from_disk(batch_id)
            if not st:
                return {"ok": False, "message": "未找到批次"}
            items = st.get("items", [])
            target = next((it for it in items if str(it.get("id", "")) == job_id), None)
            if not target:
                return {"ok": False, "message": "任务不存在或已删除"}
            # 运行中的任务：先取消，避免删除后 worker 继续落盘
            if job_id == self._active_batch_job:
                self.cancel_flag = True
                target["status"] = "cancelled"
            # 从待执行队列移除
            keep = deque()
            while self.pending:
                p = self.pending.popleft()
                if str(p.get("id", "")) != job_id:
                    keep.append(p)
            self.pending = keep
            st["items"] = [it for it in items if str(it.get("id", "")) != job_id]
            bid = str(st.get("batch_id", ""))
            if is_current:
                self._save_batch_state()
            else:
                self.batch_history[bid] = st
                try:
                    BATCH_DIR.mkdir(parents=True, exist_ok=True)
                    (BATCH_DIR / f"{bid}.json").write_text(
                        json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8"
                    )
                except OSError:
                    pass
            return {"ok": True, "job_id": job_id, "batch_id": bid,
                    "message": "已从队列移除，源文件未删除"}

    def run_cmd(
        self,
        cmd: list[str],
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        capture_tela_hud: bool = False,
    ) -> int:
        if self.cancel_flag:
            raise RuntimeError("任务已取消")
        work_cwd = cwd or BIN_DIR
        cmd_display = " ".join(f'"{c}"' if (" " in c and not c.startswith('"')) else c for c in cmd)
        self.log(f"[CMD] {cmd_display}")
        if env:
            env_summary = ", ".join(f"{k}={v}" for k, v in env.items() if v != "")
            if env_summary:
                self.log(f"[ENV] {env_summary}")

        merged_env = dict(os.environ)
        merged_env["PYTHONUNBUFFERED"] = "1"
        merged_env["PYTHONIOENCODING"] = "utf-8"
        merged_env["NO_COLOR"] = "1"
        merged_env["PIP_PROGRESS_BAR"] = "on"
        merged_env["TQDM_MININTERVAL"] = "1.0"
        if env:
            for k, v in env.items():
                if v == "":
                    merged_env.pop(k, None)
                else:
                    merged_env[k] = v

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        if capture_tela_hud:
            proc = subprocess.Popen(
                cmd,
                cwd=str(work_cwd),
                env=merged_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                creationflags=creationflags,
            )
            assert proc.stdout is not None
            stream = io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace", newline="")
        else:
            proc = subprocess.Popen(
                cmd,
                cwd=str(work_cwd),
                env=merged_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            assert proc.stdout is not None
            stream = proc.stdout
        with self.lock:
            self.proc = proc

        buf = ""
        last_cr_emit = 0.0
        in_hud = False
        hud_rows: list[str] = []
        hud_expected_rows = 0
        last_hud_emit = 0.0
        while True:
            ch = stream.read(1)
            if not ch:
                if hud_rows:
                    self.update_hud(hud_rows)
                    hud_rows = []
                if buf.strip():
                    self._raw_tail.append(ANSI_RE.sub("", buf).strip())
                    self.log(buf, preserve_ansi=capture_tela_hud)
                break

            if capture_tela_hud:
                if ch == "\n":
                    line = buf
                    buf = ""
                    if HUD_HIDE_CURSOR in line:
                        in_hud = True
                        hud_rows = []
                        hud_expected_rows = 0
                        self.update_hud_status("")
                        line = line.replace(HUD_HIDE_CURSOR, "")
                    m_up = HUD_UP_RE.search(line)
                    if m_up:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = True
                        hud_expected_rows = int(m_up.group(1))
                        hud_rows = []
                        line = HUD_UP_RE.sub("", line).lstrip("\r")
                        if not line:
                            continue
                    has_show = HUD_SHOW_CURSOR in line
                    if has_show:
                        line = line.replace(HUD_SHOW_CURSOR, "")

                    if in_hud and (HUD_EL in line or "▀" in line):
                        row = line.replace(HUD_EL, "").rstrip("\r")
                        _row_clean = ANSI_RE.sub("", row).strip()
                        if _row_clean and "▀" not in _row_clean:
                            self._raw_tail.append(_row_clean)
                        hud_rows.append(row)
                        now = time.monotonic()
                        if hud_expected_rows > 0:
                            if len(hud_rows) >= hud_expected_rows:
                                self.update_hud(hud_rows)
                                last_hud_emit = now
                        elif now - last_hud_emit >= 0.08:
                            self.update_hud(hud_rows)
                            last_hud_emit = now
                    else:
                        if in_hud:
                            if hud_rows:
                                self.update_hud(hud_rows)
                            in_hud = False
                        clean_chunk = line.replace(HUD_EL, "")
                        if clean_chunk.strip():
                            self._raw_tail.append(ANSI_RE.sub("", clean_chunk).strip())
                            self.log(clean_chunk, preserve_ansi=True)

                    if has_show:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                elif ch == "\r":
                    m_up = HUD_UP_RE.search(buf)
                    if m_up:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = True
                        hud_expected_rows = int(m_up.group(1))
                        hud_rows = []
                        buf = ""
                    elif HUD_SHOW_CURSOR in buf:
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                        buf = ""
                    elif not in_hud and HUD_EL in buf:
                        status_txt = ANSI_RE.sub("", buf.replace(HUD_EL, "")).strip()
                        # tela 的 OOM / 错误提示也用 ESC[K 状态行发出，必须落日志，否则失败时看不到原因
                        if status_txt and any(k in status_txt.lower() for k in ("tela:", "error", "fail", "out of memory", "vram", "memory", "oom", "preflight", "cannot", "insufficient")):
                            self._raw_tail.append(status_txt)
                            self.log(status_txt)
                        self.update_hud_status(status_txt if status_txt else "")
                        buf = ""
                    else:
                        # Either leading \r before a status line, or Windows CRLF \r before \n — keep buf!
                        pass
                else:
                    buf += ch
                    if buf.endswith(HUD_HIDE_CURSOR):
                        in_hud = True
                        hud_rows = []
                        hud_expected_rows = 0
                        self.update_hud_status("")
                        buf = buf[:-len(HUD_HIDE_CURSOR)]
                    elif buf.endswith(HUD_SHOW_CURSOR):
                        if hud_rows:
                            self.update_hud(hud_rows)
                        in_hud = False
                        self.update_hud_status("")
                        buf = buf[:-len(HUD_SHOW_CURSOR)]
                    elif not in_hud and buf.endswith(HUD_EL):
                        # Immediate flush for single-line boot/calibrate status ending with ESC[K
                        status_txt = ANSI_RE.sub("", buf[:-len(HUD_EL)]).strip()
                        if status_txt and any(k in status_txt.lower() for k in ("tela:", "error", "fail", "out of memory", "vram", "memory", "oom", "preflight", "cannot", "insufficient")):
                            self._raw_tail.append(status_txt)
                            self.log(status_txt)
                        self.update_hud_status(status_txt if status_txt else "")
                        buf = ""
            else:
                if ch == "\n":
                    if buf.strip():
                        self._raw_tail.append(ANSI_RE.sub("", buf).strip())
                        self.log(buf, is_progress_cr=False)
                    buf = ""
                elif ch == "\r":
                    now = time.monotonic()
                    if buf.strip() and (now - last_cr_emit >= 0.9 or "100%" in buf):
                        self.log(buf, is_progress_cr=True)
                        last_cr_emit = now
                    buf = ""
                else:
                    buf += ch

            if self.cancel_flag and proc.poll() is None:
                proc.terminate()
                break

        if capture_tela_hud and self.hud_lines:
            # Record a compact plain-text summary of the final HUD stats into latest_debug.log
            summary_parts = [
                ANSI_RE.sub("", ln).replace("▀", "").strip()
                for ln in self.hud_lines
            ]
            summary_parts = [s for s in summary_parts if s]
            if summary_parts:
                try:
                    with open(DEBUG_LOG_FILE, "a", encoding="utf-8") as lf:
                        lf.write("[TELA HUD SUMMARY]\n" + "\n".join(summary_parts) + "\n")
                except OSError:
                    pass

        rc = proc.wait()
        self.log(f"[EXIT] 子进程退出码: {rc}")
        if rc != 0:
            # 失败时把引擎原始输出尾部强制落到日志，避免 preview/HUD 模式吞掉真实错误
            err_keywords = ("error", "fail", "exception", "traceback", "out of memory", "cuda", "vram", "invalid", "denied", "cannot", "unable", "no space", "oom")
            err_lines = [ln for ln in self._raw_tail if any(k in ln.lower() for k in err_keywords)]
            if err_lines:
                for ln in err_lines[-12:]:
                    self.log(f"[引擎错误] {ln}")
            elif self._raw_tail:
                tail_lines = [ln for ln in self._raw_tail if ln][-15:]
                self.log("[引擎输出尾部（退出码非0，未匹配到关键词）]")
                for ln in tail_lines:
                    self.log(f"[引擎] {ln}")
            else:
                self.log("[引擎错误] 子进程未输出任何内容即退出，通常是启动阶段失败（显存不足/参数非法/引擎崩溃）")
        with self.lock:
            self.proc = None
        return rc

    def last_tela_error(self) -> str:
        # 优先取明确标记的引擎错误行（失败兜底捕获）
        for line in reversed(self.history):
            if "[引擎错误]" in line:
                return line.split("[引擎错误]", 1)[1].strip()
        for line in reversed(self.history):
            if "tela:" in line:
                return line.split("tela:", 1)[1].strip()
        # 最后从原始尾部找带关键词的行
        err_keywords = ("error", "fail", "exception", "out of memory", "cuda", "vram", "invalid", "oom")
        for line in reversed(list(self._raw_tail)):
            if any(k in line.lower() for k in err_keywords):
                return line
        return ""

    def cancel(self) -> None:
        self.cancel_flag = True
        with self.lock:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.terminate()
                except Exception:
                    pass


BATCH_DIR = OUTPUT_DIR / "batches"


class BatchSkipped(RuntimeError):
    """批量任务被服务端规则拦截（如素材缺失/中文正文），记为失败并继续队列。"""


def _missing_material_paths(paths: list[str]) -> list[str]:
    """返回不存在的素材绝对路径列表。空串/非本地路径（http/data）视为无需落盘校验。"""
    missing: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        p = str(raw or "").strip()
        if not p or p in seen:
            continue
        seen.add(p)
        # 远程/内嵌素材不检查本地文件
        if p.lower().startswith(("http://", "https://", "data:")):
            continue
        try:
            if not Path(p).is_file():
                missing.append(p)
        except OSError:
            missing.append(p)
    return missing


def _req_material_paths(req) -> list[str]:
    """收集一次生成要用的全部本地素材路径（兼容 VideoGenReq / ImageGenReq / SwapGenReq）。"""
    paths: list[str] = []
    if getattr(req, "ref_image", ""):
        paths.append(req.ref_image)
    paths.extend(getattr(req, "ref_items", []) or [])
    paths.extend(getattr(req, "ref_images", []) or [])
    if getattr(req, "first_frame", ""):
        paths.append(req.first_frame)
    if getattr(req, "last_frame", ""):
        paths.append(req.last_frame)
    if getattr(req, "audio_mode", "") == "custom_file" and getattr(req, "audio_file", ""):
        paths.append(req.audio_file)
    return paths


def _assert_materials_present(req, *, batch: bool = False) -> None:
    """素材缺失时在占用显存之前拦截。batch=True 抛 BatchSkipped（记失败继续队列），否则抛 RuntimeError。"""
    missing = _missing_material_paths(_req_material_paths(req))
    if not missing:
        return
    detail = "素材缺失，无法生成：" + "；".join(missing) + "。请重新上传或在原路径放回该文件后再试。"
    raise BatchSkipped(detail) if batch else RuntimeError(detail)


def _run_batch_generation(job: dict[str, Any]) -> dict[str, Any]:
    """执行一个批量任务的真实生成，复用中台正式入口的全部逻辑。"""
    payload = dict(job.get("payload") or {})
    kind = str(job.get("kind") or "video").strip().lower()

    # 生图：自然语言提示词即可，不套视频的 H3 六段 / 中文正文拦截规则
    if kind in ("image", "img", "photo", "picture"):
        image_fields = {k: v for k, v in payload.items() if k in ImageGenReq.model_fields}
        refs = payload.get("refs") or []
        if refs:
            image_fields["ref_images"] = [str(x) for x in refs]
            image_fields.setdefault("ref_image", str(refs[0]))
        req = ImageGenReq(**image_fields)
        _assert_materials_present(req, batch=True)
        _apply_workflow_to_req(req)
        cfg = load_config()
        if not cfg.get("models_dir"):
            raise BatchSkipped("请先配置模型目录")
        doc = run_tela_doctor(cfg["models_dir"])
        return _worker_gen_image(req, cfg, doc["vram_total_gb"])

    # 视频：构造请求，显式字段（workflow/seconds/size/overrides 展开）优先
    fields = {k: v for k, v in payload.items() if k in VideoGenReq.model_fields}
    # refs 是批量层字段，需映射到 VideoGenReq 的 ref_image/ref_items
    refs = payload.get("refs") or []
    if refs:
        fields["ref_items"] = [str(x) for x in refs]
        fields["ref_image"] = str(refs[0])
        fields.setdefault("video_submode", "multiref")
    req = VideoGenReq(**fields)
    # 执行前二次校验：排队期间素材可能被删，缺失则跳过该任务并给出明确路径（不阻塞整批）
    _assert_materials_present(req, batch=True)
    # 完全复用正式生成路径：预设展开 → 配置校验 → 引擎 worker（含提示词转换/中文拦截）
    _apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise BatchSkipped("请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    return _worker_gen_video(req, cfg, doc["vram_total_gb"])


TASKS = TaskManager()
app = FastAPI(title="Tela 创作中台", version="1.0.0")

# 轻量视频缩略图缓存：前端画廊用 <img> 代替几十个 <video preload="metadata">，
# 避免布局切换/滚动时浏览器同时解码多路视频造成卡顿。按需生成一次，之后直接命中文件。
THUMB_DIR = OUTPUT_DIR / ".thumbs"
try:
    THUMB_DIR.mkdir(parents=True, exist_ok=True)
except OSError:
    pass
_THUMB_LOCK = threading.Lock()


def _thumb_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for p in (
        r"C:\Users\Administrator\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe",
        r"E:\Comfy-UI\ComfyUI-aki-v1.4\python\Lib\site-packages\imageio_ffmpeg\binaries\ffmpeg-win64-v4.2.2.exe",
    ):
        if Path(p).is_file():
            return p
    return ""


@app.get("/api/thumb")
def api_thumb(url: str):
    """把 /outputs/... 视频转成 360px JPEG 缩略图并缓存，杜绝画廊多路视频解码。"""
    clean = url.split("?", 1)[0].split("#", 1)[0]
    if not clean.startswith("/outputs/"):
        raise HTTPException(status_code=400, detail="缩略图 URL 无效")
    parts = clean[len("/outputs/"):].split("/")
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail="缩略图路径无效")
    folder, name = parts
    if folder not in ("videos", "swaps", "uploads"):
        raise HTTPException(status_code=400, detail="不支持的缩略图类型")
    if not name or Path(name).name != name or ".." in name:
        raise HTTPException(status_code=400, detail="无效文件名")
    src = OUTPUT_DIR / folder / name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    if src.suffix.lower() not in (".mp4", ".mov", ".webm"):
        return FileResponse(str(src))
    dst = THUMB_DIR / f"{folder}_{Path(name).stem}_{int(src.stat().st_mtime)}.jpg"
    if not dst.is_file():
        with _THUMB_LOCK:
            if not dst.is_file():
                ffmpeg = _thumb_ffmpeg()
                if ffmpeg:
                    tmp = dst.with_name(dst.stem + ".tmp.jpg")
                    cmd = [ffmpeg, "-y", "-ss", "0.4", "-i", str(src),
                           "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "5", str(tmp)]
                    try:
                        subprocess.run(cmd, capture_output=True, timeout=12,
                                       encoding="utf-8", errors="replace")
                        if not (tmp.is_file() and tmp.stat().st_size > 0):
                            cmd[2] = "0"
                            subprocess.run(cmd, capture_output=True, timeout=12,
                                           encoding="utf-8", errors="replace")
                        if tmp.is_file() and tmp.stat().st_size > 0:
                            tmp.replace(dst)
                    except (OSError, subprocess.SubprocessError):
                        pass
    if dst.is_file():
        return FileResponse(str(dst), media_type="image/jpeg")
    raise HTTPException(status_code=404, detail="缩略图生成失败")


@app.on_event("startup")
def _prewarm_gallery_thumbs() -> None:
    """后台预热已有视频缩略图，首屏画廊直接命中缓存，不阻塞服务启动。"""
    # 先把落盘的历史批次载进内存，历史任务页重启后也能立即展示
    try:
        n = TASKS._load_batch_history_from_disk()
        if n:
            print(f"[历史批次] 已从磁盘载入 {n} 个批次")
    except Exception as exc:
        print(f"[历史批次] 载入失败：{exc}")

    def work() -> None:
        for folder in ("videos", "swaps"):
            d = OUTPUT_DIR / folder
            if not d.is_dir():
                continue
            for p in d.glob("*.mp4"):
                if p.name.endswith("_orig_ref.mp4"):
                    continue
                try:
                    api_thumb(f"/outputs/{folder}/{p.name}")
                except Exception:
                    pass
    threading.Thread(target=work, name="tela-thumb-prewarm", daemon=True).start()


app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")
app.mount("/static", StaticFiles(directory=str(STUDIO_DIR / "static")), name="static")


# ==============================================================================
# Helper Functions for Media Probing & Prompt Assembly
# ==============================================================================
def probe_media_file(file_path: Path) -> dict[str, Any]:
    ffprobe = find_tool("ffprobe")
    res: dict[str, Any] = {
        "width": 0,
        "height": 0,
        "duration": 0.0,
        "fps": 24.0,
        "has_audio": False,
        "suggested_size": "736x1312",
    }
    if not ffprobe or not file_path.is_file():
        return res
    try:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(file_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        data = json.loads(proc.stdout or "{}")
        for st in data.get("streams", []):
            ctype = st.get("codec_type")
            if ctype == "video" and res["width"] == 0:
                res["width"] = int(st.get("width") or 0)
                res["height"] = int(st.get("height") or 0)
                r_fps = st.get("r_frame_rate", "24/1")
                if "/" in r_fps:
                    num, den = r_fps.split("/", 1)
                    if float(den) > 0:
                        res["fps"] = round(float(num) / float(den), 2)
            elif ctype == "audio":
                res["has_audio"] = True
        dur = data.get("format", {}).get("duration")
        if dur:
            res["duration"] = round(float(dur), 2)

        w, h = res["width"], res["height"]
        if w > 0 and h > 0:
            ratio = w / h
            if ratio >= 1.35:
                res["suggested_size"] = "1280x704"
            elif ratio <= 0.75:
                res["suggested_size"] = "736x1312"
            elif ratio < 0.92:
                res["suggested_size"] = "736x1024"
            else:
                res["suggested_size"] = "1024x1024"
    except Exception:
        pass
    return res


def align32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def seconds_to_h3_frames(sec: float) -> int:
    """Snaps seconds @ 24fps onto MiniMax-H3's 5k+2 latent frame grid (e.g., 3s->72/73, 5s->122, 10s->242, 15s->362)."""
    if sec <= 3.2:
        return 73
    k = max(14, int(round((sec * 24 - 2) / 5.0)))
    return 5 * k + 2


def resolve_auto_checkpoint_and_lora(
    models_dir: str,
    requested_ckpt: str,
    requested_lora: str,
    prefer_role: str,  # "ref2va" | "fl2va" | "image"
) -> tuple[str, str]:
    """Resolves 'auto' checkpoint/LoRA while 100% respecting any explicit user selection!"""
    scan = scan_models_directory(Path(models_dir) if models_dir else None)
    dits = scan.get("available_dit", [])
    loras = scan.get("available_loras", [])

    # 1. Checkpoint: ONLY auto-pick when requested_ckpt is empty or 'auto'
    if not requested_ckpt or requested_ckpt == "auto":
        if prefer_role == "fl2va":
            picked = next((d["filename"] for d in dits if d["role"] == "fl2va"), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] != "image"), "")
        elif prefer_role == "ref2va":
            # 优先 convrot 版本：实测 Minimax-h3_Singularity_ref2va_v2_Pruned_int8
            # 会把 <d> 里的中文台词烧成画面字幕；而 8899 ComfyUI 链路使用的
            # minimax_h3_ref2va_pruned_int8_convrot 画面干净。同一提示词/seed/参数
            # 单变量对比已确认字幕差异来自 checkpoint，不是提示词或 LoRA。
            # 用户显式指定 checkpoint 时不覆盖（见下方 else 分支）。
            picked = next((d["filename"] for d in dits
                           if d["role"] == "ref2va" and "convrot" in d["filename"].lower()), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] == "ref2va"), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] != "image"), "")
        else:
            picked = next((d["filename"] for d in dits if d["role"] == "image"), "")
            if not picked and dits:
                picked = dits[0]["filename"]
        if not picked and dits:
            picked = dits[0]["filename"]
        final_ckpt = picked
    else:
        final_ckpt = requested_ckpt

    if not final_ckpt:
        raise RuntimeError("未检测到可用的 MiniMax-H3 主模型，请先在顶部『模型管家』下载。")

    # 2. LoRA: ONLY auto-pick when requested_lora is empty or 'auto'; NEVER override explicit 'none' or explicit filename!
    if not requested_lora or requested_lora == "auto":
        ckpt_low = final_ckpt.lower()
        if "image" in ckpt_low:
            final_lora = "none"
        elif "fl2va" in ckpt_low:
            matched = next((l["filename"] for l in loras if l["role"] == "fl2va"), "")
            final_lora = matched or "none"
        else:
            # On Pure T2V without refs, caller passes prefer_role='fl2va'; if only Ref2VA ckpt exists, default to 'none' (25-step)
            if prefer_role == "fl2va":
                final_lora = "none"
            else:
                matched = next((l["filename"] for l in loras if l["role"] == "ref2va"), "")
                final_lora = matched or "none"
    else:
        final_lora = requested_lora

    return final_ckpt, final_lora


def select_quant_and_lora_flags(
    checkpoint: str,
    lora_file: str,
    vram_total_gb: float,
    vram_policy: str,
    steps: int = 0,
    is_video: bool = True,
    loras: list | None = None,
    engine: dict | None = None,
) -> list[str]:
    """构建引擎精度/LoRA 参数。engine（来自工作流预设）显式值优先，否则沿用自动策略。"""
    engine = engine or {}
    flags: list[str] = []
    is_int4 = "int4" in checkpoint.lower()

    q_dit = (engine.get("quant_dit") or "").strip()
    if q_dit and q_dit != "auto":
        flags += ["--quant", f"dit={q_dit}"]
    else:
        if is_int4:
            flags += ["--quant", "dit=int4" if vram_policy == "speed" else "dit=w4a8"]
        else:
            flags += ["--quant", "dit=int8"]

    q_dec = (engine.get("quant_vae_dec") or "").strip()
    if q_dec and q_dec != "auto":
        flags += ["--quant", f"vae-video-dec={q_dec}"]
    elif not (vram_policy == "quality" and vram_total_gb >= 20.0):
        flags += ["--quant", "vae-video-dec=int8"]
    q_enc = (engine.get("quant_vae_enc") or "").strip()
    if q_enc and q_enc != "auto":
        flags += ["--quant", f"vae-video-enc={q_enc}"]
    q_txt = (engine.get("quant_text") or "").strip()
    if q_txt and q_txt != "auto":
        flags += ["--quant", f"text={q_txt}"]
    q_attn = (engine.get("quant_attn") or "").strip()
    if q_attn and q_attn != "auto":
        flags += ["--quant", f"attn={q_attn}"]

    vb = (engine.get("vram_budget") or "").strip()
    if vb and vb != "auto":
        flags += ["--vram-budget", vb]
    else:
        flags += compute_vram_budget_flags(vram_total_gb, vram_policy)

    if (engine.get("cuda_graph") or "").strip() not in ("", "auto"):
        flags += ["--cuda-graph", str(engine["cuda_graph"]).strip()]

    if is_video and _spark_supported():
        if vram_policy == "speed":
            flags += ["--spark", "on"]
        elif vram_policy == "quality":
            flags += ["--spark", "off"]

    # 多 LoRA：路径:权重:模式（引擎 --lora 可重复）；显式列表优先于单 lora
    if loras:
        for spec in loras:
            p = (spec.get("path") if isinstance(spec, dict) else str(spec)) or ""
            p = str(p).strip()
            if not p or p.lower() == "none":
                continue
            w = spec.get("weight", 1.0) if isinstance(spec, dict) else 1.0
            m = (spec.get("mode", "") if isinstance(spec, dict) else "") or ""
            token = f"{p}:{w}"
            if m and m != "auto":
                token = f"{token}:{m}"
            flags += ["--lora", token]
        lora_low = str((loras[0].get("path") if isinstance(loras[0], dict) else loras[0]) or "").lower()
    else:
        flags += ["--lora", "none"]
        lora_low = (lora_file or "none").lower()
        if lora_file and lora_low != "none":
            suffix = ":1.0:branch" if is_int4 else ":1.0"
            flags += ["--lora", f"{lora_file}{suffix}"]

    # Step & Sampler resolution: 显式 engine 值优先；否则 steps 参数；否则按 LoRA 名自动匹配
    exp_sampler = (engine.get("sampler") or "").strip()
    exp_cfg = (engine.get("cfg") or "").strip()
    exp_shift = (engine.get("shift") or "").strip()
    if exp_sampler and exp_sampler != "auto":
        flags += ["--sampler", exp_sampler]
    if exp_cfg and exp_cfg != "auto":
        flags += ["--cfg", exp_cfg]
    if exp_shift and exp_shift != "auto":
        flags += ["--shift", exp_shift]
    want_steps = steps or (int(engine["steps"]) if str(engine.get("steps", "")).isdigit() else 0)
    already_step = "steps" in [flags[i] for i in range(0, len(flags), 2)] or "--steps" in flags
    if want_steps > 0 and not already_step:
        flags += ["--steps", str(want_steps)]
    elif not want_steps and not already_step:
        if lora_low == "none":
            if "image" not in checkpoint.lower() and not exp_sampler:
                flags += ["--sampler", "euler", "--cfg", "1.0", "--steps", "25"]
        elif "4step" in lora_low:
            flags += ["--steps", "4"]
        elif "8step" in lora_low and not exp_sampler:
            flags += ["--sampler", "euler", "--cfg", "1.0", "--shift", "6/3", "--steps", "8"]

    return flags


def parse_extra_cli_args(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    try:
        return shlex.split(raw.strip(), posix=False)
    except Exception:
        return raw.strip().split()


# ==============================================================================
# API Models
# ==============================================================================
class ComfySetupReq(BaseModel):
    path: str


class NewbieSetupReq(BaseModel):
    path: str


class NewbieBootstrapReq(BaseModel):
    path: str
    bundle: str = "auto"  # auto | newbie_ms | newbie_lite


class DownloadReq(BaseModel):
    model_ids: list[str]


class QuantizeReq(BaseModel):
    src_checkpoint: str
    dst_filename: str = "minimax-h3-ref2va-local-int4.safetensors"


class SettingsReq(BaseModel):
    models_dir: str | None = None
    vram_policy: str | None = None
    llm_api_base: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_auto_analyze: bool | None = None


class LlmTestReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = ""


class LlmModelsReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""


class AnalyzeMediaReq(BaseModel):
    role_image: str = ""  # exactly one of role_image / guide_video is set
    guide_video: str = ""


class AiWritePromptReq(BaseModel):
    mode: str = "image"  # image | video_standard | video_multiref | video_fl2va
    images: list[str] = []  # uploaded reference images, in <Picture 1..N> order
    frame_role: str = ""  # video_fl2va with a single picture: "first" or "last"
    other_refs: list[str] = []  # tags of references the model cannot look at, e.g. ["<Video 1>", "<Audio 1>"]
    user_text: str = ""  # optional notes in any language; may be empty


class PolishPromptReq(BaseModel):
    mode: str  # image | video_base | video_multiref | video_fl2va | swap
    raw_text: str
    has_ref_image: bool = False
    blur_mode: str = "none"
    keep_bg: bool = True
    char_type: str = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: str = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    extra_ref_count: int = 0
    target_desc: str = ""  # who in <Video 1> gets replaced (essential in multi-person shots)


class LoraSpec(BaseModel):
    path: str
    weight: float = 1.0
    mode: str = ""  # "" | fold | branch | ref


class ImageGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名，非空时在 API 层展开为下列参数
    checkpoint: str = "auto"
    lora: str = "none"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    prompt: str
    aspect: str = "9:16"  # 9:16 | 16:9 | 3:4 | 1:1
    megapixels: str = "4mp"  # 4mp | 8mp | 16mp
    ref_image: str = ""
    ref_images: list[str] = []  # Native H3 multi-image reference (<Picture 1> .. <Picture 9>)
    steps: int = 0  # 0 = auto (6 for H3-Image / Pika LoRA, 25 for Ref2VA/FL2VA base); >0 = exact user steps!
    seed: int = -1
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）：quant_*/sampler/cfg/shift/vram_budget/cuda_graph/steps
    extra_args: str = ""


class VideoGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名
    checkpoint: str = "auto"
    lora: str = "auto"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    prompt: str
    video_submode: str = "standard"  # standard | multiref | fl2va
    ref_image: str = ""
    ref_items: list[str] = []  # Mixed multi-modal refs: images (<Picture N>), videos (<Video N>), audio (<Audio N>)
    first_frame: str = ""
    last_frame: str = ""
    audio_file: str = ""  # Optional external soundtrack/voice file for --audio <path>
    size: str = "1280x704"
    seconds: int = 5
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: str = "generate"  # generate | forced | custom_file | none
    seed: int = -1
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""


class SwapGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名
    checkpoint: str = "auto"
    lora: str = "auto"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    use_codecopsd: bool = False
    role_image: str
    extra_ref_images: list[str] = []  # Optional outfit/prop/scene refs (<Picture 2>, <Picture 3>...)
    guide_video: str
    role_desc: str
    target_desc: str = ""  # who in <Video 1> gets replaced (essential in multi-person shots)
    custom_prompt: str = ""
    char_type: str = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: str = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: str = "none"  # none | head_only | full_body (blurring also wipes bystanders; keep off by default)
    guide_mp: str = "auto"  # auto | 0.23 | <mp>: resolution of the guide video fed to the model
    duration_mode: str = "preview_5s"  # preview_5s | full
    start_sec: float = 4.0
    size: str = "auto"
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: str = "auto"  # auto | forced | generate | none
    seed: int = 1489
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""


# ==============================================================================
# API Routes
# ==============================================================================
@app.get("/", response_class=HTMLResponse)
def index_page() -> FileResponse:
    return FileResponse(STUDIO_DIR / "static" / "index.html")


class UiStateReq(BaseModel):
    machine: str = ""
    state: dict[str, Any] = {}


@app.get("/api/ui-state")
def api_get_ui_state() -> dict[str, Any]:
    """读取本机 UI 缓存。只有机器指纹匹配才返回，避免换机后泄露原机参数。"""
    try:
        if not UI_STATE_FILE.is_file():
            return {}
        payload = json.loads(UI_STATE_FILE.read_text(encoding="utf-8"))
        if payload.get("machine") != _machine_fingerprint():
            return {}
        return {"state": payload.get("state", {})}
    except Exception:
        return {}


@app.post("/api/ui-state")
def api_save_ui_state(req: UiStateReq) -> dict[str, Any]:
    """写入本机 UI 缓存。写到包体外的 .tela-studio-userdata，随本机保留、不随包体分发。"""
    try:
        USERDATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "machine": _machine_fingerprint(),
            "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "state": req.state,
        }
        tmp = UI_STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(UI_STATE_FILE)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


MCP_BRIDGE_URL = "http://127.0.0.1:17861"
MCP_BRIDGE_SCRIPT = STUDIO_DIR / "tela_mcp_bridge.py"
MCP_BRIDGE_LOG = STUDIO_DIR / "tela_mcp_bridge.log"
MCP_AUTOSTART_SCRIPT = STUDIO_DIR / "mcp-autostart.ps1"
MCP_RUN_NAME = "TelaMcpBridge"          # HKCU Run 项名（开机自启）


def _mcp_log_tail(max_lines: int = 40, max_chars: int = 4000) -> str:
    """读取桥接日志末尾，供界面滚动查看错误。"""
    try:
        if not MCP_BRIDGE_LOG.exists():
            return ""
        text = MCP_BRIDGE_LOG.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        tail = "\n".join(lines[-max_lines:])
        return tail[-max_chars:]
    except Exception:
        return ""


def _mcp_bridge_pid() -> int | None:
    """查 17861 监听进程 PID（Windows netstat）。"""
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and ":17861" in parts[1] and parts[3].upper() == "LISTENING":
                try:
                    return int(parts[-1])
                except ValueError:
                    return None
    except Exception:
        pass
    return None


def _mcp_last_activity(active_window: int = 2) -> dict[str, Any]:
    """本次桥接启动后最近一次工具调用，并判断当前是否处于活跃调用期。

    从日志末尾向前扫描，遇到"Tela MCP 桥接启动"即停止，确保只统计本次启动之后
    的调用（重启后不会沿用上次的调用记录）。active 表示 active_window 秒内有调用，
    供状态区分"连接中"（有调用）与"空闲中"（桥接在线但无调用）。
    """
    result: dict[str, Any] = {"text": "", "age": None, "active": False}
    log_path = STUDIO_DIR / "tela_mcp_bridge.log"
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
        for line in reversed(text.splitlines()):
            if "Tela MCP 桥接启动" in line:
                break
            if "tools/call" not in line:
                continue
            m = re.match(r"\[([^\]]+)\]", line)
            ts = m.group(1) if m else ""
            result["text"] = ts or line[:40]
            if ts:
                try:
                    dt = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                    age = (datetime.datetime.now() - dt).total_seconds()
                    if 0 <= age < 86400:
                        result["age"] = age
                        result["active"] = age <= active_window
                except Exception:
                    pass
            break
    except Exception:
        pass
    return result


@app.get("/api/mcp/status")
def api_mcp_status() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    detail: dict[str, Any] = {}
    healthy = False
    try:
        r = requests.get(MCP_BRIDGE_URL + "/health", timeout=3)
        r.raise_for_status()
        detail = r.json()
        healthy = bool(detail.get("ok")) and bool(detail.get("tools"))
    except Exception as e:
        detail = {"error": str(e)}
    activity = _mcp_last_activity()
    # netstat 在中台进程内偶发失效（如刚杀完旧桥接），用 socket 探测端口兜底，避免误报 stopped
    if not pid:
        try:
            with socket.create_connection(("127.0.0.1", 17861), timeout=1):
                pid = -1  # 端口在线但拿不到 PID，用 -1 标记，避免误判为未启动
        except OSError:
            pass
    # 细分状态：无进程=未启动；进程在但不健康=已断开；健康且有近期调用=连接中；健康但无调用=空闲中
    if not pid:
        state = "stopped"
    elif not healthy:
        state = "disconnected"
    else:
        state = "connected" if activity.get("active") else "idle"
    return {
        "ok": healthy,
        "state": state,
        "url": MCP_BRIDGE_URL + "/mcp",
        "health_url": MCP_BRIDGE_URL + "/health",
        "pid": pid,
        "tools": len(detail.get("tools") or []),
        "last_activity": activity.get("text", ""),
        "active": bool(activity.get("active")),
        "error": detail.get("error", ""),
        "log_file": str(MCP_BRIDGE_LOG),
        "log_tail": _mcp_log_tail(),
        "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@app.post("/api/mcp/open-log")
def api_mcp_open_log() -> dict[str, Any]:
    """在资源管理器中打开桥接日志所在文件夹并选中日志文件。"""
    path = MCP_BRIDGE_LOG
    opened = False
    if os.name == "nt":
        try:
            if path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                subprocess.Popen(["explorer", str(path.parent)])
            opened = True
        except Exception:
            opened = False
    return {"ok": opened, "path": str(path), "folder": str(path.parent)}


@app.post("/api/mcp/stop")
def api_mcp_stop() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    killed = False
    if pid:
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            killed = r.returncode == 0
        except Exception:
            pass
        time.sleep(0.8)
    result = api_mcp_status()
    result["stopped"] = bool(killed or not pid)
    result["previous_pid_killed"] = killed
    return result


@app.post("/api/mcp/restart")
def api_mcp_restart() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    killed = False
    if pid:
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            killed = r.returncode == 0
        except Exception:
            pass
        time.sleep(1.2)
    if not MCP_BRIDGE_SCRIPT.is_file():
        raise HTTPException(status_code=500, detail="未找到桥接脚本 tela_mcp_bridge.py")
    # 优先用 pythonw.exe 拉起桥接，彻底避免控制台黑框；缺失时退回 sys.executable + CREATE_NO_WINDOW
    bridge_exe = Path(sys.executable).with_name("pythonw.exe")
    if not bridge_exe.is_file():
        bridge_exe = Path(sys.executable)
    subprocess.Popen(
        [str(bridge_exe), str(MCP_BRIDGE_SCRIPT), "--port", "17861"],
        cwd=str(ROOT_DIR),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(12):
        time.sleep(0.5)
        try:
            r = requests.get(MCP_BRIDGE_URL + "/health", timeout=2)
            if r.ok and r.json().get("ok"):
                result = api_mcp_status()
                result["restarted"] = True
                result["previous_pid_killed"] = killed
                return result
        except Exception:
            pass
    result = api_mcp_status()
    result["restarted"] = False
    result["previous_pid_killed"] = killed
    return result


# ---------- MCP 开机自启（HKCU Run 项，带端口检测的 ps1，避免与计划任务重复启动） ----------
def _mcp_autostart_read() -> dict[str, Any]:
    """读取开机自启状态。任何异常都安全降级为未启用。"""
    enabled = False
    command = ""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_READ)
        try:
            command, _ = winreg.QueryValueEx(key, MCP_RUN_NAME)
            enabled = bool(command)
        finally:
            winreg.CloseKey(key)
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return {"enabled": enabled, "command": command, "script": str(MCP_AUTOSTART_SCRIPT)}


@app.get("/api/mcp/autostart")
def api_mcp_autostart_get() -> dict[str, Any]:
    return _mcp_autostart_read()


@app.post("/api/mcp/autostart")
def api_mcp_autostart_set(req: dict[str, Any]) -> dict[str, Any]:
    enable = bool(req.get("enabled"))
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_SET_VALUE)
        try:
            if enable:
                if not MCP_AUTOSTART_SCRIPT.is_file():
                    raise HTTPException(status_code=500, detail="未找到开机自启脚本 mcp-autostart.ps1")
                py_exe = Path(sys.executable).with_name("pythonw.exe")
                if not py_exe.is_file():
                    py_exe = Path(sys.executable)
                ps_exe = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
                command = (f'"{ps_exe}" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass '
                           f'-File "{MCP_AUTOSTART_SCRIPT}" -PyExe "{py_exe}"')
                winreg.SetValueEx(key, MCP_RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, MCP_RUN_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"设置开机自启失败：{exc}")
    return {**_mcp_autostart_read(), "ok": True}


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    cfg = load_config()
    models_path = Path(cfg["models_dir"]) if cfg.get("models_dir") else None
    cuda_info = check_cuda_runtime_details()
    drv_info = inspect_nvidia_driver()
    ffmpeg_path = find_tool("ffmpeg")
    ffprobe_path = find_tool("ffprobe")
    doctor = run_tela_doctor(cfg.get("models_dir", ""))
    scan = scan_models_directory(models_path)
    return {
        "config": cfg,
        "llm_enabled": _llm_configured(cfg),
        "env": {
            "root_dir": str(ROOT_DIR),
            "ram_total_gb": doctor.get("ram_total_gb") or get_host_ram_gb(),
            "tela_exe_ok": TELA_EXE.is_file(),
            "cublas_ok": cuda_info["ok"],
            "cuda_missing_dlls": cuda_info["missing_dlls"],
            "driver": drv_info,
            "ffmpeg_ok": bool(ffmpeg_path and ffprobe_path),
            "ffmpeg_path": ffmpeg_path,
            "doctor": doctor,
            "drives": list_windows_drives(),
        },
        "models": scan,
        "task": {
            "running": TASKS.running,
            "task_type": TASKS.task_type,
            "title": TASKS.title,
            "progress_text": TASKS.progress_text,
            "last_error": TASKS.last_error,
            "last_result": TASKS.last_result,
        },
    }


@app.get("/api/task")
def api_task_state() -> dict[str, Any]:
    return {
        "running": TASKS.running,
        "task_type": TASKS.task_type,
        "title": TASKS.title,
        "progress_text": TASKS.progress_text,
        "last_error": TASKS.last_error,
        "last_result": TASKS.last_result,
    }


@app.post("/api/task/cancel")
def api_task_cancel() -> dict[str, Any]:
    TASKS.cancel()
    return {"ok": True}


@app.get("/api/performance")
def api_performance() -> dict[str, Any]:
    """顶栏性能条实时数据：CPU / 内存 / 显存。"""
    return collect_performance()


# ==================== 版本检查更新 ====================
# 两类版本：客户端（本项目，含 Electron 壳）与 Tela 主程序（上游引擎）
CLIENT_VERSION = "1.2.0"                                # 当前客户端版本
UPDATE_REPO = "hb88888888/Tela-MinimaxH3-Studio"        # 客户端更新仓库
LOCAL_VERSION = CLIENT_VERSION                          # 兼容旧调用
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
# 上游 Tela 主程序
TELA_REPO = "sfumato-ai/tela"
TELA_API = f"https://api.github.com/repos/{TELA_REPO}/releases/latest"
TELA_EXE = ROOT_DIR / "bin" / "tela.exe"
_TELA_VERSION_CACHE = ""                                # 主程序版本启动时探测一次后缓存
_UPDATE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_UPDATE_TTL = 30.0                                      # 30 秒内不重复请求


def _ver_tuple(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:3]) if nums else (0,)


def _github_token() -> str:
    """读取本机 GitHub CLI 凭证（仅服务端使用，绝不返回前端），用于绕开匿名 API 限流。"""
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok.strip()
    try:
        candidates = [
            Path.home() / "AppData" / "Roaming" / "GitHub CLI" / "hosts.yml",
            Path.home() / ".config" / "gh" / "hosts.yml",
        ]
        for hosts in candidates:
            if hosts.is_file():
                txt = hosts.read_text(encoding="utf-8", errors="replace")
                m = re.search(r"oauth_token:\s*(\S+)", txt)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    return ""


def _detect_tela_version() -> str:
    """本机 Tela 主程序版本：优先读版本文件，缺失时尝试 tela.exe --version 探测。

    版本文件 bin/tela.version 随主程序分发；后台服务子进程输出不稳定，
    以文件为准最可靠。升级 tela.exe 时同步更新该文件即可。
    """
    global _TELA_VERSION_CACHE
    if _TELA_VERSION_CACHE:
        return _TELA_VERSION_CACHE
    version_file = ROOT_DIR / "bin" / "tela.version"
    try:
        if version_file.is_file():
            v = version_file.read_text(encoding="utf-8", errors="replace").strip()
            if v:
                _TELA_VERSION_CACHE = v.lstrip("v")
                return _TELA_VERSION_CACHE
    except Exception:
        pass
    # 兜底探测（可能失败，不影响主流程）
    try:
        if TELA_EXE.is_file():
            out = subprocess.run([str(TELA_EXE), "--version"], capture_output=True,
                                 text=True, timeout=8, encoding="utf-8", errors="replace")
            text = (out.stdout or "") + (out.stderr or "")
            m = re.search(r"tela\s+(\d+\.\d+(?:\.\d+)?)", text, re.I)
            if m:
                _TELA_VERSION_CACHE = m.group(1)
                return _TELA_VERSION_CACHE
    except Exception:
        pass
    return ""


def _spark_supported() -> bool:
    """tela v0.5.0 起移除了 --spark 参数（ABI v4 大重构），旧版保留原行为。

    版本探测为空时按旧版处理，避免误伤默认安装（当前自带 0.4.37）。
    """
    v = _detect_tela_version()
    if not v:
        return True
    return _ver_tuple(v) < (0, 5, 0)


def _check_one_release(api_url: str, repo: str, local_ver: str,
                       headers: dict[str, str]) -> dict[str, Any]:
    """检查单个仓库：返回状态、最新版本、发布页与更新提示。"""
    item: dict[str, Any] = {
        "current": local_ver, "latest": "", "status": "network_error",
        "message": "", "release_url": f"https://github.com/{repo}/releases", "repo": repo,
    }
    try:
        resp = requests.get(api_url, timeout=6, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            item["latest"] = tag.lstrip("v") if tag else ""
            item["release_url"] = data.get("html_url") or item["release_url"]
            if tag and local_ver and _ver_tuple(tag) > _ver_tuple(local_ver):
                item["status"] = "update"
                item["message"] = f"发现新版本 {tag}"
            else:
                item["status"] = "latest"
                item["message"] = "当前已是最新版本"
        elif resp.status_code == 404:
            item["status"] = "latest"
            item["message"] = "仓库暂无发布，当前已是最新"
        else:
            item["message"] = "网络连接失败，暂时无法检查更新"
    except Exception:
        item["message"] = "网络连接失败，暂时无法检查更新"
    return item


# 主程序版本在模块加载（主线程）时探测一次并落盘，避免请求线程里子进程输出不稳定
try:
    _TELA_VERSION_CACHE = _detect_tela_version() or ""
except Exception:
    _TELA_VERSION_CACHE = ""


@app.get("/api/local-versions")
def api_local_versions():
    """仅返回本机版本号，不访问网络；版本更新页进入时即时展示。"""
    return {
        "client": CLIENT_VERSION,
        "tela": _detect_tela_version() or "",
    }


@app.get("/api/check-update")
def api_check_update(force: bool = False) -> dict[str, Any]:
    """同时比对客户端与本机的 Tela 主程序与各自 GitHub 最新 release；网络异常安全降级。

    返回字段兼容旧版（顶层 current/latest/status/message/release_url 指客户端），
    并新增 client / tela 两个独立对象供「版本更新」页展示。
    """
    now = time.time()
    if (not force and _UPDATE_CACHE["data"] is not None
            and now - _UPDATE_CACHE["ts"] < _UPDATE_TTL):
        return {**_UPDATE_CACHE["data"], "cached": True}
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "Tela-Studio-Version-Check"}
    gh_tok = _github_token()
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"

    client = _check_one_release(UPDATE_API, UPDATE_REPO, CLIENT_VERSION, headers)
    tela = _check_one_release(TELA_API, TELA_REPO, _detect_tela_version(), headers)

    result: dict[str, Any] = {
        "client": client,
        "tela": tela,
        # 兼容旧字段（指向客户端）
        "current": CLIENT_VERSION,
        "latest": client["latest"],
        "status": client["status"],
        "message": client["message"],
        "release_url": client["release_url"],
        "repo": f"https://github.com/{UPDATE_REPO}",
        "releases": f"https://github.com/{UPDATE_REPO}/releases",
    }
    _UPDATE_CACHE.update(ts=now, data=result)
    return {**result, "cached": False}


@app.post("/api/cache/clean")
def api_cache_clean() -> dict[str, Any]:
    """清理生成缓存（outputs/cache + .tmp/.part），不动作品文件。"""
    try:
        return clean_generated_cache()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"清理缓存失败：{exc}")


@app.post("/api/models/unload")
def api_models_unload() -> dict[str, Any]:
    """卸载模型/释放显存。tela 每任务独立进程，正常无残留；这里只清理异常遗留的 tela 进程。"""
    if TASKS.running:
        return {"ok": False, "message": "正在生成中，无法卸载模型。请先等待或取消任务。"}
    killed: list[str] = []
    if os.name == "nt":
        try:
            ps = (
                "$p=Get-Process tela -EA SilentlyContinue; "
                "if($p){$p | ForEach-Object {\"PID $($_.Id)\"}; $p | Stop-Process -Force -EA SilentlyContinue}"
            )
            r = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            killed = [x.strip() for x in (r.stdout or "").splitlines() if x.strip()]
        except Exception:
            pass
    if killed:
        return {"ok": True, "message": f"已结束 {len(killed)} 个残留 tela 进程，显存已释放。", "processes": killed}
    return {"ok": True, "message": "当前无常驻模型占用，显存已由系统自动释放。"}


@app.get("/api/_diag")
def api_diag() -> dict[str, Any]:
    import sys as _sys
    return {
        "cwd": os.getcwd(),
        "root_dir": str(ROOT_DIR),
        "bin_dir": str(BIN_DIR),
        "tela_exe": str(TELA_EXE),
        "tela_exists": TELA_EXE.is_file(),
        "python": _sys.executable,
        "pid": os.getpid(),
    }


@app.get("/api/logs/full")
def api_logs_full() -> dict[str, Any]:
    return {"lines": list(TASKS.history), "log_file": str(DEBUG_LOG_FILE)}


@app.get("/api/logs/stream")
async def api_logs_stream() -> StreamingResponse:
    q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=500)
    for old_line in list(TASKS.history):
        try:
            q.put_nowait({"line": old_line})
        except queue.Full:
            break
    if TASKS.hud_lines:
        try:
            q.put_nowait({"hud_lines": list(TASKS.hud_lines)})
        except queue.Full:
            pass
    if TASKS.hud_status:
        try:
            q.put_nowait({"hud_status": TASKS.hud_status})
        except queue.Full:
            pass
    TASKS.subscribers.append(q)

    async def event_gen():
        try:
            while True:
                try:
                    ev = q.get_nowait()
                    yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
                    await asyncio.sleep(0.15)
        finally:
            if q in TASKS.subscribers:
                TASKS.subscribers.remove(q)

    return StreamingResponse(event_gen(), media_type="text/event-stream")


@app.post("/api/pick-folder")
def api_pick_folder() -> dict[str, str]:
    if os.name != "nt":
        return {"path": ""}
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms; "
        "$f = New-Object System.Windows.Forms.FolderBrowserDialog; "
        "$f.Description = '请选择文件夹'; "
        "$f.ShowNewFolderButton = $true; "
        "if ($f.ShowDialog() -eq 'OK') { [Console]::Out.Write($f.SelectedPath) }"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Sta", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return {"path": (proc.stdout or "").strip()}
    except Exception:
        return {"path": ""}


def _resolve_comfy_models_dir(raw_path: str) -> Path:
    p = Path(raw_path.strip().strip('"'))
    if (p / "diffusion_models").is_dir() or (p / "vae").is_dir() or p.name.lower() == "models":
        return p
    if (p / "models").is_dir():
        return p / "models"
    if (p / "ComfyUI" / "models").is_dir():
        return p / "ComfyUI" / "models"
    return p


def _try_copy_cublas_from_paths(extra_roots: list[Path]) -> str:
    """Adds discovered local CUDA 12 runtime dirs to PATH without copying NVIDIA DLLs, and borrows local ffmpeg if present."""
    if os.name != "nt":
        return "已就绪"
    details = check_cuda_runtime_details()
    added_sources: list[str] = []
    if not details["ok"]:
        cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        cur_norm = {p.rstrip("\\/").lower() for p in cur_parts}
        for dll_name in list(details["missing_dlls"]):
            candidates: list[Path] = []
            for r in extra_roots:
                if r and r.is_dir():
                    try:
                        candidates.extend(r.rglob(dll_name))
                    except OSError:
                        pass
            if candidates:
                newest = sorted(candidates, key=lambda x: x.stat().st_mtime, reverse=True)[0]
                parent_str = str(newest.parent)
                if parent_str.rstrip("\\/").lower() not in cur_norm:
                    cur_parts.insert(0, parent_str)
                    cur_norm.add(parent_str.rstrip("\\/").lower())
                added_sources.append(parent_str)
        if added_sources:
            os.environ["PATH"] = os.pathsep.join(cur_parts)
    # Also borrow ffmpeg.exe / ffprobe.exe if present in those local AI folders
    for tool_stem in ("ffmpeg", "ffprobe"):
        if not find_tool(tool_stem):
            exe = f"{tool_stem}.exe"
            for r in extra_roots:
                if r and r.is_dir():
                    found_exes = list(r.rglob(exe))
                    if found_exes:
                        shutil.copy2(str(found_exes[0]), str(BIN_DIR / exe))
                        break
    return added_sources[0] if added_sources else ("已就绪" if details["ok"] else "")


@app.post("/api/setup-comfyui")
def api_setup_comfyui(req: ComfySetupReq) -> dict[str, Any]:
    if not req.path.strip():
        raise HTTPException(status_code=400, detail="请先选择或输入你的 ComfyUI 目录路径")
    models_dir = _resolve_comfy_models_dir(req.path)
    if not models_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"找不到目录：{models_dir}")

    for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
        (models_dir / sub).mkdir(parents=True, exist_ok=True)

    linked = flatten_subfolders_with_hardlinks(models_dir)
    # Try borrowing cublasLt64_12.dll from ComfyUI portable or Conda immediately
    search_roots = [
        models_dir.parent.parent / "python_embeded",
        models_dir.parent / "venv",
        Path(os.environ.get("CONDA_PREFIX", "")) if os.environ.get("CONDA_PREFIX") else Path(""),
    ]
    copied_from = _try_copy_cublas_from_paths([r for r in search_roots if str(r)])

    set_persistent_env_models(str(models_dir))
    cfg = load_config()
    cfg["onboarding_done"] = True
    cfg["user_mode"] = "comfyui"
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)

    return {
        "ok": True,
        "models_dir": str(models_dir),
        "linked_count": len(linked),
        "linked_files": linked[:20],
        "cublas_copied_from": copied_from,
        "scan": scan_models_directory(models_dir),
    }


@app.post("/api/setup-newbie")
def api_setup_newbie(req: NewbieSetupReq) -> dict[str, Any]:
    raw = req.path.strip().strip('"')
    if not raw:
        raise HTTPException(status_code=400, detail="请选择模型存放文件夹路径")
    models_dir = Path(raw)
    try:
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (models_dir / sub).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无法创建目录 {models_dir}：{exc}")

    set_persistent_env_models(str(models_dir))
    cfg = load_config()
    cfg["onboarding_done"] = True
    cfg["user_mode"] = "newbie"
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)
    return {
        "ok": True,
        "models_dir": str(models_dir),
        "scan": scan_models_directory(models_dir),
    }


@app.post("/api/settings")
def api_save_settings(req: SettingsReq) -> dict[str, Any]:
    cfg = load_config()
    if req.models_dir is not None and req.models_dir.strip():
        mdir = _resolve_comfy_models_dir(req.models_dir)
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (mdir / sub).mkdir(parents=True, exist_ok=True)
        flatten_subfolders_with_hardlinks(mdir)
        set_persistent_env_models(str(mdir))
        cfg["models_dir"] = str(mdir)
    if req.vram_policy is not None:
        cfg["vram_policy"] = req.vram_policy
    if req.llm_api_base is not None:
        cfg["llm_api_base"] = req.llm_api_base.strip()
    if req.llm_api_key is not None:
        cfg["llm_api_key"] = req.llm_api_key.strip()
    if req.llm_model is not None:
        cfg["llm_model"] = req.llm_model.strip()
    if req.llm_auto_analyze is not None:
        cfg["llm_auto_analyze"] = bool(req.llm_auto_analyze)
    save_config(cfg)
    return {"ok": True, "config": cfg}


# ==============================================================================
# Environment Auto-Fixers (Full CUDA 12 Runtime DLLs + Portable FFmpeg)
# ==============================================================================
def _local_ai_search_roots() -> list[Path]:
    roots: list[Path] = []
    for p in (
        os.environ.get("CONDA_PREFIX", ""),
        str(Path(sys.executable).resolve().parent),
        r"C:\AIGC",
        r"D:\AIGC",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
        os.path.join(os.environ.get("USERPROFILE", ""), "anaconda3"),
        os.path.join(os.environ.get("USERPROFILE", ""), "miniconda3"),
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA",
    ):
        if p and Path(p).is_dir():
            roots.append(Path(p))
    return roots


def _worker_fix_cublas() -> dict[str, Any]:
    details = check_cuda_runtime_details()
    if details["ok"]:
        TASKS.log("✓ CUDA 12 全套核心运行库 (cudart / cublas / cublasLt) 已就绪！")
        return {"ok": True, "source": "already_installed"}

    TASKS.log(f"正在本机检测现有 CUDA 12 运行库 (需补齐: {', '.join(details['missing_dlls'])}) ...")
    found_dir = _try_copy_cublas_from_paths(_local_ai_search_roots())
    details = check_cuda_runtime_details()
    if details["ok"]:
        TASKS.log(f"✓ 已自动关联本机现有 CUDA 12 运行库：{found_dir}")
        return {"ok": True, "source": found_dir}

    missing = details["missing_dlls"]
    pkgs: list[str] = []
    if "cudart64_12.dll" in missing:
        pkgs.append("nvidia-cuda-runtime-cu12")
    if "cublas64_12.dll" in missing or "cublasLt64_12.dll" in missing:
        pkgs.append("nvidia-cublas-cu12")

    TASKS.log(f"⬇ 正在通过 pip 安装 NVIDIA 官方 CUDA 12 运行库包 ({', '.join(pkgs)}，保留完整官方包与许可)...")
    rc = TASKS.run_cmd([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--only-binary=:all:",
        *pkgs,
        "-i",
        "https://pypi.tuna.tsinghua.edu.cn/simple",
    ])
    if rc != 0:
        TASKS.log("清华源响应超时，尝试官方 PyPI 源安装...")
        rc = TASKS.run_cmd([
            sys.executable,
            "-m",
            "pip",
            "install",
            "--only-binary=:all:",
            *pkgs,
        ])
    if rc != 0:
        raise RuntimeError("自动安装 CUDA 12 运行库失败，请检查网络连接或参考 README 手动安装 NVIDIA CUDA Toolkit 12。")

    importlib.invalidate_caches()
    injected = inject_nvidia_cuda_paths()
    if not check_cuda_runtime_details()["ok"]:
        raise RuntimeError("已执行安装但仍未检测到 CUDA 12 DLL，请重启程序或参考 README 手动安装 NVIDIA CUDA Toolkit 12。")

    TASKS.log(f"✓ 已通过官方 pip 包完整就位 CUDA 12 运行库：{', '.join(str(p) for p in injected)}")
    return {"ok": True, "packages": pkgs, "paths": [str(p) for p in injected]}


@app.post("/api/fix-cublas")
def api_fix_cublas() -> dict[str, Any]:
    TASKS.start_task("env_fix", "自动补齐 CUDA 12 全套运行库", _worker_fix_cublas)
    return {"ok": True}


def _download_file_stream(url: str, dst: Path, label: str) -> bool:
    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        with requests.get(url, stream=True, timeout=30) as resp:
            if not resp.ok:
                return False
            total_bytes = int(resp.headers.get("content-length") or 0)
            done_bytes = 0
            last_report_mb = -5
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 512):
                    if TASKS.cancel_flag:
                        raise RuntimeError("任务已取消")
                    if not chunk:
                        continue
                    f.write(chunk)
                    done_bytes += len(chunk)
                    done_mb = int(done_bytes / (1024 * 1024))
                    if done_mb - last_report_mb >= 10:
                        last_report_mb = done_mb
                        if total_bytes > 0:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB / {total_bytes // (1024 * 1024)} MB")
                        else:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB")
        if tmp.is_file() and tmp.stat().st_size > 10 * 1024 * 1024:
            if dst.exists():
                dst.unlink()
            tmp.replace(dst)
            return True
    except RuntimeError:
        raise
    except Exception as exc:
        TASKS.log(f"  ⚠ 镜像直连提示 ({label}): {exc}")
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return False


def _worker_fix_ffmpeg() -> dict[str, Any]:
    if find_tool("ffmpeg") and find_tool("ffprobe"):
        TASKS.log("✓ FFmpeg 与 FFprobe 音视频组件已就绪！")
        return {"ok": True}

    _try_copy_cublas_from_paths(_local_ai_search_roots())
    if find_tool("ffmpeg") and find_tool("ffprobe"):
        TASKS.log("✓ 已从本机现有环境自动关联 FFmpeg 与 FFprobe！")
        return {"ok": True}

    if os.name == "nt":
        TASKS.log("⬇ 正在通过国内 HF-Mirror 高速拉取免安装绿色版 FFmpeg 与 FFprobe (无需管理员权限或 winget)...")
        for exe_name in ("ffmpeg.exe", "ffprobe.exe"):
            stem = exe_name.replace(".exe", "")
            if find_tool(stem):
                continue
            mirror_url = f"https://hf-mirror.com/lj1995/VoiceConversionWebUI/resolve/main/{exe_name}"
            ok = _download_file_stream(mirror_url, BIN_DIR / exe_name, exe_name)
            if ok:
                TASKS.log(f"  ✓ 免安装组件已就位：{BIN_DIR / exe_name}")

    if find_tool("ffmpeg") and find_tool("ffprobe"):
        return {"ok": True}

    TASKS.log("正在尝试调用系统 winget 兜底安装 FFmpeg ...")
    rc = TASKS.run_cmd([
        "winget",
        "install",
        "--id",
        "Gyan.FFmpeg",
        "-e",
        "--accept-source-agreements",
        "--accept-package-agreements",
    ])
    refresh_windows_path()
    if rc != 0 and not (find_tool("ffmpeg") and find_tool("ffprobe")):
        raise RuntimeError("自动配置 FFmpeg 未成功，请检查网络连接后重试。")
    TASKS.log(f"✓ FFmpeg 安装就绪：{find_tool('ffmpeg')}")
    return {"ok": True}


@app.post("/api/fix-ffmpeg")
def api_fix_ffmpeg() -> dict[str, Any]:
    TASKS.start_task("env_fix", "自动配置免安装 FFmpeg 音视频组件", _worker_fix_ffmpeg)
    return {"ok": True}


def _worker_fix_all_env() -> dict[str, Any]:
    _worker_fix_cublas()
    _worker_fix_ffmpeg()
    return {"ok": True}


@app.post("/api/fix-all-env")
def api_fix_all_env() -> dict[str, Any]:
    TASKS.start_task("env_fix", "一键自动补齐 CUDA 12 运行库与 FFmpeg", _worker_fix_all_env)
    return {"ok": True}


# ==============================================================================
# Smart Dual-Source Model Downloader (ModelScope -> HF-Mirror with Xet Disabled)
# ==============================================================================
def _ensure_download_sdks() -> None:
    missing: list[str] = []
    for mod, pkg in (("modelscope", "modelscope"), ("huggingface_hub", "huggingface_hub")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        TASKS.log(f"正在通过清华镜像准备下载引擎 ({', '.join(missing)}) ...")
        rc = TASKS.run_cmd([
            sys.executable,
            "-m",
            "pip",
            "install",
            "-U",
            *missing,
            "-i",
            "https://pypi.tuna.tsinghua.edu.cn/simple",
        ])
        if rc != 0:
            raise RuntimeError("安装下载组件失败，请检查网络连接。")


def _worker_download_models(model_ids: list[str], models_dir: Path) -> dict[str, Any]:
    if not check_cuda_runtime_details()["ok"]:
        TASKS.log("▶ [前置环境自检 1/2] 检测到缺少 CUDA 12 运行库，正在自动静默补齐...")
        _worker_fix_cublas()
    if not (find_tool("ffmpeg") and find_tool("ffprobe")):
        TASKS.log("▶ [前置环境自检 2/2] 检测到缺少 FFmpeg 音视频组件，正在自动静默配齐...")
        _worker_fix_ffmpeg()
    if not model_ids:
        TASKS.log("✓ 运行环境与所选套餐模型已全部齐备！")
        return {"ok": True, "completed": []}
    _ensure_download_sdks()
    catalog_by_id = {m["id"]: m for m in MODEL_CATALOG}
    targets = [catalog_by_id[mid] for mid in model_ids if mid in catalog_by_id]
    if not targets:
        raise RuntimeError("未选择有效的模型项")

    total = len(targets)
    completed: list[str] = []

    for idx, item in enumerate(targets, start=1):
        if TASKS.cancel_flag:
            break
        cat_dir = models_dir / item["category"]
        cat_dir.mkdir(parents=True, exist_ok=True)
        final_dst = cat_dir / item["filename"]

        if final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
            TASKS.log(f"[{idx}/{total}] ✓ 已存在，自动跳过：{item['name']} ({item['filename']})")
            completed.append(item["filename"])
            continue

        TASKS.log(f"[{idx}/{total}] ⬇ 准备下载：{item['name']} (约 {item['size_gb']} GB)")
        downloaded_ok = False

        # Priority 1: ModelScope Domestic Aliyun CDN
        if item.get("ms_repo") and item.get("ms_path"):
            TASKS.log(f"  → 优先连接阿里云 ModelScope 满速源：{item['ms_repo']} ...")
            ms_script = (
                "import sys, traceback, logging\n"
                "logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')\n"
                "print(f'[ModelScope] 请求仓库={sys.argv[1]} 文件={sys.argv[2]} 保存目录={sys.argv[3]}', flush=True)\n"
                "try:\n"
                "    from modelscope.hub.file_download import model_file_download\n"
                "    p = model_file_download(model_id=sys.argv[1], file_path=sys.argv[2], local_dir=sys.argv[3])\n"
                "    print('MS_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            stage_dir = models_dir if "/" in item["ms_path"] else cat_dir
            rc = TASKS.run_cmd([
                sys.executable,
                "-u",
                "-c",
                ms_script,
                item["ms_repo"],
                item["ms_path"],
                str(stage_dir),
            ])
            cand_in_stage = stage_dir / item["ms_path"]
            if rc == 0 and final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
                downloaded_ok = True
            elif rc == 0 and cand_in_stage.is_file() and cand_in_stage.stat().st_size > 5 * 1024 * 1024:
                shutil.move(str(cand_in_stage), str(final_dst))
                downloaded_ok = True
            else:
                TASKS.log("  ⚠ ModelScope 源未完成，自动切换至 HF-Mirror 国内镜像源兜底...")

        # Priority 2: HF-Mirror with HF_HUB_DISABLE_XET=1 (avoids overseas Xet throttling!)
        if not downloaded_ok and item.get("hf_repo") and item.get("hf_path"):
            TASKS.log(f"  → 连接 HF-Mirror 国内镜像高速 HTTP 直连 (已关闭海外 Xet 限速)：{item['hf_repo']} ...")
            tmp_dl = models_dir / "_studio_dl_tmp"
            tmp_dl.mkdir(parents=True, exist_ok=True)
            hf_script = (
                "import os, sys, traceback\n"
                "os.environ['HF_HUB_DISABLE_XET'] = '1'\n"
                "os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'\n"
                "print('[HF-Mirror] 镜像站=' + os.environ['HF_ENDPOINT'] + ' XET禁用=' + os.environ['HF_HUB_DISABLE_XET'] + ' 仓库=' + sys.argv[1] + ' 文件=' + sys.argv[2], flush=True)\n"
                "try:\n"
                "    from huggingface_hub import hf_hub_download\n"
                "    p = hf_hub_download(repo_id=sys.argv[1], filename=sys.argv[2], local_dir=sys.argv[3])\n"
                "    print('HF_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            rc = TASKS.run_cmd(
                [sys.executable, "-u", "-c", hf_script, item["hf_repo"], item["hf_path"], str(tmp_dl)],
                env={"HF_HUB_DISABLE_XET": "1", "HF_ENDPOINT": "https://hf-mirror.com"},
            )
            staged_file = tmp_dl / item["hf_path"]
            if rc == 0 and staged_file.is_file() and staged_file.stat().st_size > 5 * 1024 * 1024:
                shutil.move(str(staged_file), str(final_dst))
                if final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
                    downloaded_ok = True
                    shutil.rmtree(str(tmp_dl), ignore_errors=True)

        if not downloaded_ok:
            raise RuntimeError(f"下载失败：{item['name']} ({item['filename']})，支持重新点击断点续传。")

        TASKS.log(f"  ✓ 下载就位：{final_dst}")
        completed.append(item["filename"])

    flatten_subfolders_with_hardlinks(models_dir)
    return {"ok": True, "completed": completed}


@app.post("/api/download-models")
def api_download_models(req: DownloadReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先完成模型存放目录设置")
    mdir = Path(cfg["models_dir"])
    TASKS.start_task("download", f"环境自检 + 智能双源下载 ({len(req.model_ids)} 项模型)", _worker_download_models, req.model_ids, mdir)
    return {"ok": True}


@app.post("/api/oneclick-bootstrap")
def api_oneclick_bootstrap(req: NewbieBootstrapReq) -> dict[str, Any]:
    raw = req.path.strip().strip('"')
    if not raw:
        raise HTTPException(status_code=400, detail="请先选择模型存放文件夹路径")
    models_dir = Path(raw)
    try:
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (models_dir / sub).mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无法创建目录 {models_dir}：{exc}")

    set_persistent_env_models(str(models_dir))
    cfg = load_config()
    cfg["onboarding_done"] = True
    cfg["user_mode"] = "newbie"
    cfg["models_dir"] = str(models_dir)
    save_config(cfg)

    bundle = req.bundle
    if bundle == "auto":
        drv = inspect_nvidia_driver()
        bundle = "newbie_ms" if drv.get("vram_total_gb", 0.0) >= 20.0 else "newbie_lite"

    scan = scan_models_directory(models_dir)
    missing_ids = [
        item["id"]
        for item in scan["catalog"]
        if bundle in item.get("required_for", []) and not item.get("installed")
    ]
    bundle_label = {"newbie_ms": "24G+魔搭满速全家桶", "newbie_lite": "6G-16G甜品卡INT4全家桶", "image_only": "超清生图极简包"}.get(bundle, "轻量 INT4 全家桶")
    TASKS.start_task(
        "download",
        f"一键全自动配齐：CUDA 12 + FFmpeg + {bundle_label}",
        _worker_download_models,
        missing_ids,
        models_dir,
    )
    return {"ok": True, "models_dir": str(models_dir), "bundle": bundle, "queued_models": len(missing_ids)}


# ==============================================================================
# Local INT4 Quantizer (Bake 11.8GB INT4 locally from 21GB INT8 in ~20s)
# ==============================================================================
def _worker_quantize_int4(models_dir: Path, src_ckpt: str, dst_name: str) -> dict[str, Any]:
    src_path = models_dir / "diffusion_models" / src_ckpt
    if not src_path.is_file():
        raise RuntimeError(f"找不到源模型：{src_path}")
    if not dst_name.endswith(".safetensors"):
        dst_name += ".safetensors"
    dst_path = models_dir / "diffusion_models" / dst_name
    cmd = [
        str(TELA_EXE),
        "quantize",
        "--models",
        str(models_dir),
        "--in",
        str(src_path),
        "-o",
        str(dst_path),
    ]
    TASKS.log(f"执行本地显卡 INT4 压制：{' '.join(cmd)}")
    rc = TASKS.run_cmd(cmd)
    if rc != 0 or not dst_path.is_file():
        raise RuntimeError("本地压制 INT4 未成功，请查看实时日志。")
    return {"ok": True, "output_model": dst_name}


@app.post("/api/quantize-int4")
def api_quantize_int4(req: QuantizeReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="尚未配置模型目录")
    TASKS.start_task(
        "quantize",
        f"本机压制极速 INT4 权重 ({req.dst_filename})",
        _worker_quantize_int4,
        Path(cfg["models_dir"]),
        req.src_checkpoint,
        req.dst_filename,
    )
    return {"ok": True}


# ==============================================================================
# File Upload, Gallery, Folder Opener & Prompt Polisher
# ==============================================================================
@app.post("/api/upload")
async def api_upload_file(file: UploadFile = File(...)) -> dict[str, Any]:
    ext = Path(file.filename or "upload.bin").suffix.lower()
    # tela.exe 在 Windows 下不能处理中文路径：ffprobe 会把参数变成乱码并返回 status 1。
    # 落盘文件名必须纯 ASCII；中文原名只保留在 orig_name 里给用户看。
    raw_stem = Path(file.filename or "media").stem
    safe_stem = re.sub(r"[^A-Za-z0-9_-]+", "_", raw_stem).strip("_")[:40] or "media"
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_name = f"{ts}_{safe_stem}{ext}"
    dst = OUTPUT_DIR / "uploads" / out_name
    content = await file.read()
    dst.write_bytes(content)
    if ext in (".mp4", ".mov", ".mkv", ".webm", ".avi"):
        media_type = "video"
        meta = probe_media_file(dst)
    elif ext in (".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg"):
        media_type = "audio"
        meta = probe_media_file(dst)
    else:
        media_type = "image"
        meta = {}
    return {
        "ok": True,
        "path": str(dst),
        "url": f"/outputs/uploads/{out_name}",
        "filename": out_name,
        "orig_name": file.filename or out_name,
        "media_type": media_type,
        "meta": meta,
    }


def _find_prompt_for_output(name: str) -> str:
    """按作品名时间戳前缀找回生成时的 prompt txt（历史作品没有 sidecar 时靠它）。"""
    cache_dir = OUTPUT_DIR / "cache"
    if not cache_dir.is_dir():
        return ""
    stem = Path(name).stem
    parts = stem.split("_")
    if len(parts) < 3:
        return ""
    prefix = f"{parts[0]}_{parts[1]}_{parts[2]}_"
    try:
        cands = sorted(
            (p for p in cache_dir.glob(prefix + "*_prompt.txt")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return ""
    for p in cands:
        try:
            return p.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
    return ""


def _aspect_label(w: int, h: int) -> str:
    """把像素尺寸化简为最接近的常见画幅比例标签。"""
    if not w or not h:
        return ""
    import math
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    common = [(9, 16), (16, 9), (3, 4), (4, 3), (1, 1), (9, 19.5), (2.39, 1), (1, 2.39)]
    best, best_err = None, 1e9
    for cw, ch in common:
        err = abs(rw / rh - cw / ch)
        if err < best_err:
            best_err, best = err, (cw, ch)
    if best_err <= 0.06:
        cw, ch = best
        return f"{int(cw) if float(cw).is_integer() else cw}:{int(ch) if float(ch).is_integer() else ch}"
    return f"{rw}:{rh}"


@app.get("/api/gallery")
def api_gallery(limit: int = 4) -> dict[str, Any]:
    # 工作台「最近生成的作品」只取最近 N 个（默认 4），新作品自然顶掉旧的
    items: list[dict[str, Any]] = []
    for folder, kind in (("swaps", "swap"), ("videos", "video"), ("images", "image")):
        d = OUTPUT_DIR / folder
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.suffix.lower() not in (".png", ".jpg", ".webp", ".mp4"):
                continue
            if p.name.endswith("_orig_ref.mp4"):
                continue
            orig_pair = d / f"{p.stem}_orig_ref.mp4"
            item = {
                "kind": kind,
                "name": p.name,
                "url": f"/outputs/{folder}/{p.name}",
                "orig_url": f"/outputs/{folder}/{orig_pair.name}" if orig_pair.is_file() else "",
                "mtime": p.stat().st_mtime,
                "time_str": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%m-%d %H:%M"),
                "size_mb": round(p.stat().st_size / (1024**2), 2),
                "start_time_str": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y - %m - %d  %H:%M"),
            }
            item["thumb_url"] = (
                "/api/thumb?url=" + quote(f"/outputs/{folder}/{p.name}", safe="")
                if kind in ("video", "swap") else item["url"]
            )
            # 读取生成时写入的 sidecar（开始时间、总耗时、尺寸等）
            meta_path = Path(str(p) + ".meta.json")
            if meta_path.is_file():
                try:
                    item.update(json.loads(meta_path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
            # 提示词：sidecar 没有时，从 outputs/cache 同前缀 prompt txt 找回（每个作品各自独立）
            if not item.get("prompt"):
                found = _find_prompt_for_output(p.name)
                if found:
                    item["prompt"] = found
            # 尺寸/画幅/分辨率一律不在列表阶段探测：画廊与作品库只返回 sidecar 里已有的字段，
            # 缺失的交给详情弹窗打开时按需调 /api/work-info 只探测当前一个作品（见下方接口）。
            items.append(item)
    items.sort(key=lambda x: x["mtime"], reverse=True)
    limit = max(1, min(int(limit), 60))
    return {"items": items[:limit]}


@app.get("/api/library")
def api_library(offset: int = 0, limit: int = 24) -> dict[str, Any]:
    """作品库轻量分页接口：只返回展示所需字段，不做 ffprobe / prompt 扫描。
    前端滚动到底加载下一页，避免一次渲染全部作品造成卡顿。"""
    all_items: list[dict[str, Any]] = []
    for folder, kind in (("swaps", "swap"), ("videos", "video"), ("images", "image")):
        d = OUTPUT_DIR / folder
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.suffix.lower() not in (".png", ".jpg", ".webp", ".mp4"):
                continue
            if p.name.endswith("_orig_ref.mp4"):
                continue
            mt = p.stat().st_mtime
            url = f"/outputs/{folder}/{p.name}"
            all_items.append({
                "kind": kind,
                "name": p.name,
                "url": url,
                "thumb_url": ("/api/thumb?url=" + quote(url, safe="")) if kind in ("video", "swap") else url,
                "mtime": mt,
                "time_str": datetime.datetime.fromtimestamp(mt).strftime("%m-%d %H:%M"),
                "date_key": datetime.datetime.fromtimestamp(mt).strftime("%Y-%m-%d"),
            })
    all_items.sort(key=lambda x: x["mtime"], reverse=True)
    total = len(all_items)
    offset = max(0, int(offset))
    limit = max(1, min(int(limit), 60))
    return {"items": all_items[offset:offset + limit], "total": total, "offset": offset, "limit": limit}


# 详情弹窗按需探测缓存：key=folder/name:mtime，作品未变则直接命中，避免重复起 ffprobe 进程
_WORK_INFO_CACHE: dict[str, dict[str, Any]] = {}
_WORK_INFO_LOCK = threading.Lock()


@app.get("/api/work-info")
def api_work_info(url: str) -> dict[str, Any]:
    """打开作品详情时才调用：只读当前这一个作品，返回 sidecar 参数 + 尺寸探测结果。
    列表接口（gallery / library）一律不探测，杜绝打开页面时的批量 ffprobe 卡顿。"""
    clean = url.split("?", 1)[0].split("#", 1)[0]
    if not clean.startswith("/outputs/"):
        raise HTTPException(status_code=400, detail="作品 URL 无效")
    parts = clean[len("/outputs/"):].split("/")
    if len(parts) != 2:
        raise HTTPException(status_code=400, detail="作品路径无效")
    folder, name = parts
    folder_kind = {"images": "image", "videos": "video", "swaps": "swap", "uploads": "image"}
    if folder not in folder_kind:
        raise HTTPException(status_code=400, detail="不支持的作品类型")
    if not name or Path(name).name != name or ".." in name:
        raise HTTPException(status_code=400, detail="无效文件名")
    src = OUTPUT_DIR / folder / name
    if not src.is_file():
        raise HTTPException(status_code=404, detail="作品文件不存在")

    mt = src.stat().st_mtime
    cache_key = f"{folder}/{name}:{mt}"
    with _WORK_INFO_LOCK:
        cached = _WORK_INFO_CACHE.get(cache_key)
        if cached is not None:
            return cached

    info: dict[str, Any] = {
        "kind": folder_kind[folder],
        "name": name,
        "size_mb": round(src.stat().st_size / (1024**2), 2),
        "time_str": datetime.datetime.fromtimestamp(mt).strftime("%m-%d %H:%M"),
        "start_time_str": datetime.datetime.fromtimestamp(mt).strftime("%Y - %m - %d  %H:%M"),
    }
    # 1) 生成时写入的 sidecar：参数全部来自这里，零成本
    meta_path = Path(str(src) + ".meta.json")
    if meta_path.is_file():
        try:
            info.update(json.loads(meta_path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    # 2) 提示词兜底：sidecar 没有时从 cache 找回
    if not info.get("prompt"):
        found = _find_prompt_for_output(name)
        if found:
            info["prompt"] = found
    # 3) 尺寸探测：仅当 sidecar 没写尺寸时才探测当前这一个作品（唯一会起 ffprobe 的地方）
    if not info.get("size"):
        w, h = 0, 0
        for fp in (
            r"C:\Users\Administrator\AppData\Local\Microsoft\WinGet\Links\ffprobe.EXE",
            r"E:\App\LibTV Desktop\resources\media-runtime\bin\ffprobe.exe",
        ):
            if Path(fp).is_file():
                try:
                    pr = subprocess.run(
                        [fp, "-v", "error", "-select_streams", "v:0",
                         "-show_entries", "stream=width,height",
                         "-of", "csv=p=0:s=x", str(src)],
                        capture_output=True, text=True, timeout=8,
                        encoding="utf-8", errors="replace",
                    )
                    mm = re.search(r"(\d+)\s*x\s*(\d+)", pr.stdout or "")
                    if mm:
                        w, h = int(mm.group(1)), int(mm.group(2))
                        break
                except Exception:
                    continue
        if not (w and h):
            probe = probe_media_file(src)
            w, h = int(probe.get("width") or 0), int(probe.get("height") or 0)
        if w and h:
            info["size"] = f"{w} x {h}"
    # 4) 画幅/分辨率：从最终尺寸纯计算补齐（sidecar 已有尺寸也能补全，零探测成本）
    size_m = re.search(r"(\d+)\s*[x×]\s*(\d+)", str(info.get("size") or ""), re.I)
    if size_m:
        w, h = int(size_m.group(1)), int(size_m.group(2))
        if w and h:
            if not info.get("aspect") and not info.get("ratio"):
                info["aspect"] = info["ratio"] = _aspect_label(w, h)
            if info.get("kind") != "image" and not info.get("resolution"):
                short = min(w, h)
                for label, px in (("1080p", 1080), ("720p", 720), ("480p", 480), ("360p", 360)):
                    if short >= px * 0.85:
                        info["resolution"] = label
                        break
                else:
                    info["resolution"] = f"{short}p"

    with _WORK_INFO_LOCK:
        if len(_WORK_INFO_CACHE) > 200:
            _WORK_INFO_CACHE.clear()
        _WORK_INFO_CACHE[cache_key] = info
    return info


class DeleteGalleryReq(BaseModel):
    kind: str  # swap | video | image
    name: str


@app.post("/api/gallery/delete")
def api_gallery_delete(req: DeleteGalleryReq) -> dict[str, Any]:
    folder_map = {"swap": "swaps", "video": "videos", "image": "images"}
    folder = folder_map.get(req.kind)
    if not folder:
        raise HTTPException(status_code=400, detail="无效的作品类型")
    name = req.name.strip()
    if not name or "/" in name or "\\" in name or ".." in name or Path(name).name != name:
        raise HTTPException(status_code=400, detail="无效的文件名")
    base_dir = (OUTPUT_DIR / folder).resolve()
    target = (base_dir / name).resolve()
    if target.parent != base_dir or not target.is_file():
        raise HTTPException(status_code=404, detail="找不到指定作品文件")
    deleted: list[str] = []
    try:
        target.unlink()
        deleted.append(target.name)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"删除文件失败：{exc}")
    if req.kind == "swap":
        orig_pair = (base_dir / f"{target.stem}_orig_ref.mp4").resolve()
        if orig_pair.parent == base_dir and orig_pair.is_file():
            try:
                orig_pair.unlink()
                deleted.append(orig_pair.name)
            except OSError:
                pass
    return {"ok": True, "deleted": deleted}


@app.post("/api/open-folder")
def api_open_folder() -> dict[str, Any]:
    if os.name == "nt":
        subprocess.Popen(["explorer", str(OUTPUT_DIR)])
    return {"ok": True, "path": str(OUTPUT_DIR)}


def _llm_is_local(base_url: str) -> bool:
    try:
        host = (urlparse(base_url.strip()).hostname or "").lower()
    except Exception:
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local")


def _llm_configured(cfg: dict[str, Any]) -> bool:
    base = (cfg.get("llm_api_base") or "").strip()
    key = (cfg.get("llm_api_key") or "").strip()
    return bool(base) and (bool(key) or _llm_is_local(base))


def _llm_chat_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    return url


def _llm_models_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    if not url.endswith("/models"):
        url = url + "/models"
    return url


def _llm_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    k = api_key.strip()
    if k:
        headers["Authorization"] = f"Bearer {k}"
    return headers


def _extract_llm_content(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [str(p.get("text", "")) for p in content if isinstance(p, dict) and p.get("type") == "text"]
        return "\n".join(parts).strip()
    return ""


def _parse_llm_json(raw: str) -> dict[str, Any]:
    txt = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S | re.I).strip()
    m_fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", txt, flags=re.S | re.I)
    if m_fence:
        txt = m_fence.group(1).strip()
    else:
        s_idx = txt.find("{")
        e_idx = txt.rfind("}")
        if s_idx != -1 and e_idx > s_idx:
            txt = txt[s_idx : e_idx + 1]
    obj = json.loads(txt)
    if not isinstance(obj, dict):
        raise ValueError("JSON root is not an object")
    return obj


def _ensure_upload_path(raw_path: str) -> Path:
    p = Path(raw_path.strip()).resolve()
    uploads_root = (OUTPUT_DIR / "uploads").resolve()
    try:
        p.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="仅支持分析当前工作台已上传的素材文件") from exc
    if not p.is_file():
        raise HTTPException(status_code=404, detail="找不到已上传的素材文件，请重新上传")
    return p


def _image_to_data_uri(img_path: Path, max_side: int = 1024) -> str:
    """Base64 data URI of an uploaded image; large or exotic-format files are downscaled through ffmpeg."""
    ffmpeg = find_tool("ffmpeg")
    ext = img_path.suffix.lower()
    need_resize = bool(ffmpeg) and (img_path.stat().st_size > 900_000 or ext not in (".jpg", ".jpeg", ".png", ".webp"))
    if need_resize:
        tmp_jpg = OUTPUT_DIR / "cache" / f"_vlm_{os.getpid()}_{int(time.time() * 1000)}.jpg"
        try:
            proc = subprocess.run(
                [
                    ffmpeg, "-y", "-v", "error", "-i", str(img_path),
                    "-vf", f"scale='if(gt(iw,ih),min({max_side},iw),-2)':'if(gt(iw,ih),-2,min({max_side},ih))'",
                    "-q:v", "4", "-frames:v", "1", str(tmp_jpg),
                ],
                capture_output=True,
                timeout=15, encoding="utf-8", errors="replace",
            )
            if proc.returncode == 0 and tmp_jpg.is_file() and tmp_jpg.stat().st_size > 0:
                return "data:image/jpeg;base64," + base64.b64encode(tmp_jpg.read_bytes()).decode("ascii")
        except Exception:
            pass
        finally:
            tmp_jpg.unlink(missing_ok=True)
    mime = mimetypes.guess_type(str(img_path))[0] or "image/jpeg"
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(img_path.read_bytes()).decode("ascii")


def _video_frames_to_data_uri(video_path: Path) -> str:
    """Three frames of the clip (20% / 50% / 80%) tiled side by side, so the model sees the whole clip at once."""
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=400, detail="抽取视频画面需要 FFmpeg，请先在顶部『模型管家』一键配置。")
    meta = probe_media_file(video_path)
    width, height = int(meta.get("width") or 0), int(meta.get("height") or 0)
    cell_w, cell_h = (288, 512) if height > width else (512, 288)
    full_dur = float(meta.get("duration") or 0.0)
    stamps = [max(0.0, full_dur * r) for r in (0.2, 0.5, 0.8)] if full_dur > 1.5 else [0.0]
    inputs: list[str] = []
    for ts in stamps:
        inputs += ["-ss", f"{ts:.2f}", "-i", str(video_path)]
    fit = f"scale={cell_w}:{cell_h}:force_original_aspect_ratio=decrease,pad={cell_w}:{cell_h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
    graph = "".join(f"[{i}:v]{fit}[f{i}];" for i in range(len(stamps)))
    graph += "".join(f"[f{i}]" for i in range(len(stamps))) + f"hstack=inputs={len(stamps)}"
    tmp_jpg = OUTPUT_DIR / "cache" / f"_vlm_{os.getpid()}_{int(time.time() * 1000)}.jpg"
    try:
        proc = subprocess.run(
            [ffmpeg, "-y", "-v", "error", *inputs, "-filter_complex", graph, "-q:v", "4", "-frames:v", "1", str(tmp_jpg)],
            capture_output=True,
            timeout=30, encoding="utf-8", errors="replace",
        )
        if proc.returncode != 0 or not tmp_jpg.is_file() or tmp_jpg.stat().st_size == 0:
            raise HTTPException(status_code=500, detail="从原视频抽取画面失败，请确认视频文件完整。")
        return "data:image/jpeg;base64," + base64.b64encode(tmp_jpg.read_bytes()).decode("ascii")
    finally:
        tmp_jpg.unlink(missing_ok=True)


_VISION_MODEL_HINT = "请到右上角『⚙ 设置』换成支持看图的模型（如 qwen-vl-max、glm-4.5v、gpt-4o-mini）。"


def _vision_error(resp: requests.Response, model_name: str) -> HTTPException:
    snippet = resp.text[:200].strip()
    if resp.status_code in (400, 404, 422):
        # The request is otherwise trivial, so a client error here almost always means the model cannot take images
        return HTTPException(
            status_code=400,
            detail=f"当前模型「{model_name}」不支持看图或名称有误。{_VISION_MODEL_HINT}（服务商返回 {resp.status_code}：{snippet}）",
        )
    return HTTPException(status_code=502, detail=f"视觉模型返回错误 ({resp.status_code})：{snippet}")


@app.post("/api/llm/test")
def api_llm_test(req: LlmTestReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    model = (req.llm_model or cfg.get("llm_model") or "").strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请填写 API Key（本地 Ollama / LM Studio 可留空）")
    if not model:
        raise HTTPException(status_code=400, detail="请先填写模型名称")

    t0 = time.monotonic()
    try:
        resp = requests.post(
            _llm_chat_url(base),
            headers=_llm_headers(key),
            json={"model": model, "messages": [{"role": "user", "content": "Reply with OK only."}], "max_tokens": 64, "temperature": 0},
            timeout=30,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="连接超时（30秒），请检查网络、代理或接口地址。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"无法连接到接口：{exc}") from exc

    latency_ms = int((time.monotonic() - t0) * 1000)
    if resp.status_code == 401:
        raise HTTPException(status_code=502, detail="鉴权失败 (401)：API Key 无效或已过期。")
    if resp.status_code == 404:
        raise HTTPException(status_code=502, detail="路径或模型不存在 (404)：请检查 Base URL（通常以 /v1 结尾）和模型名。")
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"接口返回错误 ({resp.status_code})：{resp.text[:200].strip()}")
    try:
        data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail="接口返回的不是有效 JSON，请确认 Base URL 指向 OpenAI 兼容接口。") from exc
    return {"ok": True, "model": data.get("model") or model, "reply": _extract_llm_content(data)[:60], "latency_ms": latency_ms}


@app.post("/api/llm/models")
def api_llm_models(req: LlmModelsReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请先填写 API Key")
    try:
        resp = requests.get(_llm_models_url(base), headers=_llm_headers(key), timeout=15)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取模型列表失败：{exc}") from exc
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"该服务商不支持拉取模型列表 ({resp.status_code})，请手动填写模型名称。")
    try:
        data = resp.json()
        raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        ids = {str(m.get("id") or m.get("name") or "").strip() for m in raw_items if isinstance(m, dict)}
        models = sorted(i for i in ids if i)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"解析模型列表失败：{exc}") from exc
    return {"ok": True, "models": models[:300]}


@app.post("/api/analyze-media")
def api_analyze_media(req: AnalyzeMediaReq) -> dict[str, Any]:
    """Looks at the uploaded role image and/or source video with the configured vision model and returns form fields."""
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『⚙ 设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    has_role = bool(req.role_image.strip())
    has_video = bool(req.guide_video.strip())
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『⚙ 设置』填写模型名称。")
    if not has_role and not has_video:
        raise HTTPException(status_code=400, detail="请先上传角色参考图或原动作视频。")

    strict = "Return STRICT JSON only — no markdown fences, no commentary. "
    if has_role:
        path = _ensure_upload_path(req.role_image)
        image_uri = _image_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form for a video generation model. The image is the reference of the NEW "
            "character that will replace a person in a video. " + strict +
            "Keys:\n"
            '- "role_desc": concise English description (20-40 words) of the visible traits that distinguish this character: '
            "gender and age impression, hair or headwear, every clothing layer with its color, notable accessories, body type. "
            "For cartoons, mascots or anime also give proportions (e.g. oversized round head, short stubby limbs) and rendering style. "
            "Only describe what is visible; do not describe the background; do not write tags like <Picture 1>.\n"
            '- "char_type": "realistic", "cartoon_3d" or "anime".\n'
            '- "is_turnaround": true only if the image is a multi-view character sheet showing the same character several times.\n'
            '- "crop_warning": if the image looks like an uncropped phone screenshot (black bars, status or UI buttons, very large blank margins), '
            "a short Chinese tip telling the user to crop it to the subject; otherwise \"\"."
        )
        user_content: Any = [
            {"type": "text", "text": "Describe the character in this reference image."},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]
    else:
        path = _ensure_upload_path(req.guide_video)
        image_uri = _video_frames_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form. The image shows one frame, or several frames side by side (left to right), "
            "taken from the SOURCE video that will be edited: ONE person in it will be replaced by a new character. Decide who. " + strict +
            "Keys:\n"
            '- "target_desc": an English phrase, without a leading article, that singles out the person to replace by what makes them '
            "visually distinct from everyone else in the frames (clothing pieces and colors, position such as in the center, "
            "gender or age when obvious). Example: young man in the white dress shirt and dark tie standing in the center. "
            'If the frames show only one person, return "".\n'
            '- "shot_note": one short Chinese sentence (40 chars max) naming who you picked, so the user can confirm or edit it, '
            'e.g. "已选中画面中间穿白衬衫打领带的男生". If only one person: "单人镜头，第 1 项留空即可".\n'
            "If the frames show different people, pick the one who appears in the most frames, or the most central one."
        )
        user_content = [
            {"type": "text", "text": "Who in these source-video frames should be replaced?"},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]

    try:
        resp = requests.post(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            json={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
                "max_tokens": 1200,
            },
            timeout=60,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="看图识别超时（60秒），请重试或换一个更快的视觉模型。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    raw_text = _extract_llm_content(resp.json())
    try:
        parsed = _parse_llm_json(raw_text)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"模型返回的内容不是有效 JSON，请重试或更换视觉模型。") from exc

    if has_role:
        char_type = str(parsed.get("char_type") or "").strip().lower()
        return {
            "ok": True,
            "model": model_name,
            "role_desc": str(parsed.get("role_desc") or "").strip(),
            "char_type": char_type if char_type in ("realistic", "cartoon_3d", "anime") else "realistic",
            "is_turnaround": str(parsed.get("is_turnaround")).strip().lower() in ("true", "1", "yes"),
            "crop_warning": str(parsed.get("crop_warning") or "").strip(),
        }
    target_desc = str(parsed.get("target_desc") or "").strip()
    return {
        "ok": True,
        "model": model_name,
        "target_desc": re.sub(r"^(the|a|an)\s+", "", target_desc, flags=re.I) if target_desc else "",
        "shot_note": str(parsed.get("shot_note") or "").strip(),
    }


def _clean_model_output(text: str) -> str:
    """Drops reasoning blocks and code fences some models wrap around their answer."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I).strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    return t.strip()


@app.post("/api/ai-write-prompt")
def api_ai_write_prompt(req: AiWritePromptReq) -> dict[str, Any]:
    """Writes a complete prompt for the image / video panel by looking at the uploaded reference pictures.
    Tag numbering must match what the render workers pass to tela: pictures become <Picture 1..N> in upload order,
    and videos / audios are numbered per kind (<Video N>, <Audio N>)."""
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『⚙ 设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『⚙ 设置』填写模型名称。")
    if req.mode not in ("image", "video_standard", "video_multiref", "video_fl2va"):
        raise HTTPException(status_code=400, detail=f"无效的写词模式：{req.mode}")
    image_uris = [_image_to_data_uri(_ensure_upload_path(p)) for p in req.images[:9] if p.strip()]
    if not image_uris:
        raise HTTPException(status_code=400, detail="没有参考图时请先写几句草稿，再点「AI 写提示词」。")

    pics = ", ".join(f"<Picture {i}>" for i in range(1, len(image_uris) + 1))
    unseen = [t.strip() for t in req.other_refs if re.fullmatch(r"<(?:Video|Audio) \d+>", t.strip())]
    notes = (req.user_text or "").strip()
    notes_line = (
        f" The user's notes (any language, may be rough): \"{notes[:800]}\". Use them for the scene, action, mood and spoken "
        "lines (keep spoken lines in their original language, inside quotes); ignore bracketed placeholders like [填写...]."
        if notes else " The user wrote no notes: choose a natural scene and action that fit what the pictures show."
    )
    unseen_line = (
        " The user also attached references you cannot see: " + ", ".join(unseen)
        + ". Add them the same way as the pictures: for each <Video N> a subject_definitions line '<Video N>: motion and camera "
        "reference.' and a retention_analysis line '<Video N>: attribute_transfer - transfer camera movement and motion rhythm.'; "
        "for each <Audio N> '<Audio N>: vocal timbre / rhythm reference.' and '<Audio N>: reference - retain vocal tone / musical beat.'."
        if unseen else ""
    )
    only = " Output ONLY the prompt text: no explanations, no markdown fences."
    headers_3 = "integrated_multimodal_description:\noverall_soundscape:\nnon_diegetic_music:\n"

    if req.mode == "video_multiref":
        sys_prompt = (
            "You write prompts for MiniMax-H3 Ref2VA video generation (sfumato-ai/tela). "
            f"The attached pictures are the references, in order: {pics}. Write the exact 6-section English H3 format with these "
            "headers, each on its own line, in this order:\n"
            "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\noverall_soundscape:\nnon_diegetic_music:\n"
            "subject_definitions: one line per picture, '<Subject N>: who or what is in <Picture N>' with the key visible features "
            "(identity, outfit, style). summary: '[reference generation]' plus one line on what the shot shows. retention_analysis: "
            "every <Picture N> is fully_preserved (exact identity, outfit and key visual details). detailed_description: '[Shot 1]' "
            "with concrete continuous actions and interactions between the subjects and explicit camera moves that suit how they look. "
            f"overall_soundscape: ambience and physical action sounds, no dialogue. non_diegetic_music: N/A.{unseen_line}{notes_line}{only}"
        )
    elif req.mode == "video_fl2va":
        if len(image_uris) >= 2:
            frames = "<Picture 1> is the FIRST frame and <Picture 2> is the LAST frame of one continuous shot."
        elif req.frame_role == "last":
            frames = "<Picture 1> is the FINAL frame of the shot: describe the motion that leads into it."
        else:
            frames = "<Picture 1> is the opening frame of the shot: carry the action forward naturally."
        sys_prompt = (
            "You write prompts for MiniMax-H3 first/last-frame (FL2VA) video generation (sfumato-ai/tela). " + frames
            + " Write the exact 3-section English H3 format with these headers, each on its own line:\n" + headers_3
            + "integrated_multimodal_description: start with '[Shot 1]' and describe ONE continuous camera move with physically "
            "plausible motion that leads from the first frame to the last (what the subject does, how light and the surroundings "
            "change, how the camera pushes or pans). overall_soundscape: ambience and physical action sounds. "
            f"non_diegetic_music: N/A.{notes_line}{only}"
        )
    elif req.mode == "video_standard":
        sys_prompt = (
            "You write prompts for MiniMax-H3 image-to-video generation (sfumato-ai/tela). <Picture 1> is the starting frame of the shot."
            " Write the exact 3-section English H3 format with these headers, each on its own line:\n" + headers_3
            + "integrated_multimodal_description: start with '[Shot 1] Starting from <Picture 1>, ' then describe the subject, one "
            "concrete continuous action with realistic physics, and explicit camera work ([static], [zoom], tracking). "
            f"overall_soundscape: ambience and physical action sounds. non_diegetic_music: N/A.{notes_line}{only}"
        )
    else:
        sys_prompt = (
            "You write prompts for MiniMax-H3 image generation (sfumato-ai/tela). "
            f"The attached pictures are the references, in order: {pics}. Write ONE photographic English prompt (40-100 words): "
            "shot framing, the subject and outfit taken strictly from the references (cite <Picture N> whenever a reference defines "
            "a person, outfit or object), the environment, lens and lighting (e.g. 35mm natural light, crisp direct flash), natural "
            f"skin and fabric texture. Never contradict the references. No tag spam such as 'masterpiece, 8k'.{notes_line}{only}"
        )

    content: list[dict[str, Any]] = [{"type": "text", "text": (f"Notes: {notes}" if notes else "No notes.") + " Write the prompt."}]
    for i, uri in enumerate(image_uris, 1):
        content.append({"type": "text", "text": f"<Picture {i}>:"})
        content.append({"type": "image_url", "image_url": {"url": uri}})

    try:
        resp = requests.post(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            json={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": content},
                ],
                "temperature": 0.35,
                "max_tokens": 3000,
            },
            timeout=90,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="AI 写提示词超时（90秒），请重试或换一个更快的模型。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    out = _clean_model_output(_extract_llm_content(resp.json()))
    if not out:
        raise HTTPException(status_code=502, detail="模型返回了空内容，请重试或更换模型。")
    return {"ok": True, "prompt": out, "model": model_name}


@app.post("/api/polish-prompt")
def api_polish_prompt(req: PolishPromptReq) -> dict[str, str]:
    cfg = load_config()
    text = req.raw_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="请先输入简要画面或角色要点，再调用 AI 扩写")
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未在右上角『⚙ 设置』配置大模型接口；无 AI 接口时可直接使用面板中自动生成的提示词，或点『📋 套用模板』按钮。")

    base_url = _llm_chat_url(cfg["llm_api_base"])

    if req.mode == "swap":
        target_raw = req.target_desc.strip()
        if target_raw:
            target_subject = f"the blurred {target_raw}" if req.blur_mode != "none" else f"the {target_raw}"
        else:
            target_subject = "the blurred person" if req.blur_mode != "none" else "the main person"
        turnaround_hint = (
            "<Picture 1> is a multi-view character turnaround sheet of ONE single character; explicitly instruct to render only ONE character matching all views of <Picture 1>. "
            if req.is_turnaround
            else ""
        )
        extra_hint = (
            f"Reference additional visual details from {', '.join(f'<Picture {i}>' for i in range(2, req.extra_ref_count + 2))}. "
            if req.extra_ref_count > 0
            else ""
        )
        if req.char_type == "cartoon_3d":
            type_hint = (
                "The target character is a 3D cartoon / chibi / mascot character (NOT a human). "
                "Translate any Chinese notes into vivid positive English visual traits (head-to-body ratio, chubby/compact body build, short limbs, surface texture, facial features, bare feet if applicable — convert negatives like '不穿鞋' into positive phrasing like 'bare round feet'). "
                "Do NOT invent human hairstyle, clothing, or tall human proportions; explicitly preserve the original 3D cartoon proportions without stretching into human limbs. "
            )
        elif req.char_type == "anime":
            type_hint = (
                "The target character is a 2D/3D anime stylized character. "
                "Translate Chinese notes into concrete positive English visual traits (anime facial proportions, hair, outfit, cel-shaded/stylized rendering) without forcing photorealistic human skin. "
            )
        else:
            type_hint = (
                "The target character is a realistic human. "
                "Translate Chinese notes into concrete positive English appearance traits (facial identity, hairstyle, outfit fabric textures). "
            )
        bg_clause = (
            "Preserve the scene background, camera motion, and lighting from <Video 1>."
            if req.keep_bg
            else "Preserve the motion rhythm and camera movement from <Video 1>, allowing a fitting new background environment."
        )
        if req.prompt_style == "h3_6section":
            sys_prompt = (
                "You are the official MiniMax-H3 Ref2VA & sfumato-ai/tela character-swap prompt engineer. "
                "Rewrite the user's character description into the exact 6-section English H3 Ref2VA format in this strict order:\n"
                "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\noverall_soundscape:\nnon_diegetic_music:\n"
                f"{type_hint}{turnaround_hint}{extra_hint}"
                f"State that {target_subject} is fully replaced by <Subject 1> from <Picture 1>, who stands in the same position and performs the same actions. "
                "Define the other people and the scene as a separate fully_preserved subject. "
                "In retention_analysis, mark <Subject 1> as fully_preserved (locking exact visual design and proportions) and the replaced person's motion as attribute_transfer. "
                f"{bg_clause} Set non_diegetic_music to N/A unless requested. Output ONLY the 6-section English prompt."
            )
        else:
            sys_prompt = (
                "You are the official prompt engineer for sfumato-ai/tela Ref2VA character swap. "
                "Rewrite the user's character notes into ONE concise, pure-English prompt referencing <Video 1> and <Picture 1>. "
                f"{type_hint}{turnaround_hint}{extra_hint}"
                f"Start with 'Replace {target_subject} in <Video 1> with the character from <Picture 1>', then state that the character stands "
                f"in the same position and repeats the same actions. {bg_clause} "
                "Preserve any <Picture 2>, <Picture 3> tags if present. Output ONLY the English prompt."
            )
    elif req.mode == "image":
        sys_prompt = (
            "You are the official prompt engineer for sfumato-ai/tela MiniMax-H3-Image photography. "
            "Rewrite the user's idea into a concrete, photographic English prompt (shot framing, outfit fabric textures, "
            "environment details, optical lens & lighting like 35mm natural light or direct flash, natural skin pores). "
            "Avoid tag spam like 'masterpiece, 8k, best quality'. Keep any <Picture N> tags intact. Output ONLY the prompt."
        )
    elif req.mode == "video_multiref":
        sys_prompt = (
            "You are the official MiniMax-H3 Ref2VA prompt writer (following MiniMax's h3-prompt-writing SKILL.md). "
            "Rewrite the user's request into the exact 6-section English H3 Ref2VA format in this strict order:\n"
            "subject_definitions:\n"
            "summary:\n"
            "retention_analysis:\n"
            "detailed_description:\n"
            "overall_soundscape:\n"
            "non_diegetic_music:\n"
            "Keep <Picture N>, <Video N>, <Audio N> labels consistent across sections, and keep spoken dialogue in its original language inside quotes. "
            "Output ONLY the 6-section prompt."
        )
    else:
        sys_prompt = (
            "You are the official MiniMax-H3 T2VA/I2VA/FL2VA prompt writer (following MiniMax's h3-prompt-writing SKILL.md). "
            "Rewrite the user's idea into the exact 3-section English H3 Base format in this strict order:\n"
            "integrated_multimodal_description:\n"
            "overall_soundscape:\n"
            "non_diegetic_music:\n"
            "Describe concrete camera moves ([pan], [zoom], [static], tracking), continuous physical actions, and preserve any <Picture N>, || cuts, or quoted Chinese dialogue verbatim. "
            "Output ONLY the 3-section prompt."
        )

    headers = _llm_headers(cfg.get("llm_api_key", ""))
    try:
        resp = requests.post(
            base_url,
            headers=headers,
            json={
                "model": cfg.get("llm_model") or "deepseek-chat",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": text},
                ],
                "temperature": 0.35,
            },
            timeout=25,
        )
        if not resp.ok:
            raise HTTPException(status_code=502, detail=f"大模型接口返回错误 ({resp.status_code}): {resp.text[:160]}")
        out = _extract_llm_content(resp.json())
        return {"prompt": out, "engine": "llm"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型 API 失败: {exc}")


# ==============================================================================
# Three Generation Pipelines: Image, Video+Audio, and Character Swap
# ==============================================================================
IMAGE_SIZE_MAP = {
    ("9:16", "4mp"): "1728x2368",
    ("9:16", "8mp"): "2432x3328",
    ("9:16", "16mp"): "3456x4672",
    ("2:3", "4mp"): "1632x2464",
    ("2:3", "8mp"): "2304x3456",
    ("2:3", "16mp"): "3264x4896",
    ("3:4", "4mp"): "1728x2304",
    ("3:4", "8mp"): "2432x3264",
    ("3:4", "16mp"): "3456x4608",
    ("4:3", "4mp"): "2304x1728",
    ("4:3", "8mp"): "3264x2464",
    ("4:3", "16mp"): "4608x3456",
    ("3:2", "4mp"): "2464x1632",
    ("3:2", "8mp"): "3456x2304",
    ("3:2", "16mp"): "4896x3264",
    ("16:9", "4mp"): "2560x1440",
    ("16:9", "8mp"): "3840x2176",
    ("16:9", "16mp"): "5120x2880",
    ("21:9", "4mp"): "3040x1312",
    ("21:9", "8mp"): "4320x1856",
    ("21:9", "16mp"): "6112x2624",
    ("1:1", "4mp"): "2048x2048",
    ("1:1", "8mp"): "2816x2816",
    ("1:1", "16mp"): "4096x4096",
}


_TELA_RENDER_HELP_CACHE: str | None = None


def _get_tela_render_help() -> str:
    global _TELA_RENDER_HELP_CACHE
    if _TELA_RENDER_HELP_CACHE is not None:
        return _TELA_RENDER_HELP_CACHE
    if not TELA_EXE.is_file():
        return ""
    try:
        proc = subprocess.run(
            [str(TELA_EXE), "render", "--help"],
            cwd=str(BIN_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        _TELA_RENDER_HELP_CACHE = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return _TELA_RENDER_HELP_CACHE
    except Exception:
        return ""


def _write_utf8_prompt_file(prefix: str, prompt_text: str) -> Path:
    """Writes prompt as pure UTF-8 (no BOM) file for `tela render --prompt @file.txt`.
    Bypasses Windows C++ char** argv CP936/GBK transcoding corruption on Chinese prompts & multiline text!
    """
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S_%f")
    pfile = OUTPUT_DIR / "cache" / f"{prefix}_{ts}_prompt.txt"
    pfile.write_text(prompt_text.strip(), encoding="utf-8")
    TASKS.log(f"[PROMPT UTF-8] {prompt_text.strip()}")
    return pfile


_COMPLETE_PROMPT_RE = re.compile(
    r"<Video\s+\d+>|<Audio\s+\d+>|^\s*(subject_definitions:|integrated_multimodal_description:)",
    re.IGNORECASE | re.MULTILINE,
)
_SWAP_WRAP_HEAD = "replace the "
_SWAP_WRAP_MID = " in <video 1> with a single character ("


def _is_complete_prompt(text: str) -> bool:
    """A text that already addresses references by tag or uses the H3 section format is a full prompt."""
    return bool(_COMPLETE_PROMPT_RE.search(text or ""))


def _build_swap_prompt(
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


def _unwrap_nested_swap_prompt(prompt: str) -> str:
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
    return inner if _is_complete_prompt(inner) else text


def _is_video_path(p: str) -> bool:
    return Path(p).suffix.lower() in (".mp4", ".mov", ".mkv", ".webm", ".avi")


# Resolution the guide video is fed to the model at (`--ref guide.mp4:<mp>` -> guide_megapixels). tela's
# default is 0.23; 0.46 kept cartoon head-to-body proportions clearly closer to the reference sheet in
# repeated A/B runs on 2026-12-03, at roughly +40% sampling time.
GUIDE_MP_CARTOON = "0.46"


def _resolve_guide_mp(guide_mp: str, char_type: str) -> str:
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


def _is_audio_path(p: str) -> bool:
    return Path(p).suffix.lower() in (".wav", ".mp3", ".m4a", ".flac", ".aac", ".ogg")


def _worker_gen_image(req: ImageGenReq, cfg: dict[str, Any], vram_tier: float) -> dict[str, Any]:
    models_dir = cfg["models_dir"]
    size = IMAGE_SIZE_MAP.get((req.aspect, req.megapixels), "1728x2368")
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_name = f"img_{ts}_{size}.png"
    out_path = OUTPUT_DIR / "images" / out_name

    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(models_dir, req.checkpoint, req.lora, "image")
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        final_ckpt,
        "--image-vae",
        str((getattr(req, "engine", {}) or {}).get("image_vae") or "auto"),
        *select_quant_and_lora_flags(final_ckpt, final_lora, vram_gb, policy, steps=req.steps, is_video=False,
                                     loras=getattr(req, "loras", None), engine=getattr(req, "engine", None)),
        "--size",
        size,
        "--frames",
        "1",
        "--seed",
        str(req.seed),
        *parse_extra_cli_args(req.extra_args),
    ]

    refs = [r.strip() for r in req.ref_images if r.strip()]
    if not refs and req.ref_image.strip():
        refs = [req.ref_image.strip()]
    refs = refs[:9]

    prompt = req.prompt.strip()
    if refs:
        mp_cap = "0.92mp" if len(refs) <= 2 else "0.5mp"
        for rp in refs:
            cmd += ["--ref", f"{rp}:{mp_cap}"]
        if "<Picture" not in prompt:
            if len(refs) == 1:
                prompt = f"Portrait of the character from <Picture 1>, {prompt}"
            else:
                pic_tags = " and ".join(f"<Picture {i}>" for i in range(1, len(refs) + 1))
                prompt = f"Compose scene combining {pic_tags}: {prompt}"

    pfile = _write_utf8_prompt_file("img", prompt)
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]
    TASKS.log(f"执行超清生图 ({size}, 参考图数={len(refs)}) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"生图失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")
    return {
        "kind": "image",
        "url": f"/outputs/images/{out_name}",
        "name": out_name,
        "size": size,
    }


def _worker_gen_video(req: VideoGenReq, cfg: dict[str, Any], vram_tier: str) -> dict[str, Any]:
    models_dir = cfg["models_dir"]
    frames = seconds_to_h3_frames(req.seconds)
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_name = f"vid_{ts}_{req.seconds}s.mp4"
    out_path = OUTPUT_DIR / "videos" / out_name

    # Resolve audio argument (--audio generate | forced | <path> | none)
    audio_arg = req.audio_mode
    if req.audio_mode == "custom_file":
        if req.audio_file.strip() and Path(req.audio_file.strip()).is_file():
            audio_arg = req.audio_file.strip()
        else:
            audio_arg = "generate"
    elif req.audio_mode == "forced":
        # Ensure at least one input video has an audio track; otherwise fallback to generate
        cand_vids = [p for p in req.ref_items if _is_video_path(p)]
        if cand_vids and any(probe_media_file(Path(v)).get("has_audio") for v in cand_vids):
            audio_arg = "forced"
        else:
            TASKS.log("提示：参考素材中未检测到原视频音轨，已自动切换为 AI 同步立体声生成 (generate)。")
            audio_arg = "generate"

    submode = req.video_submode or "standard"
    is_pure_t2v = (
        submode == "standard"
        and not req.ref_image.strip()
        and not any(x.strip() for x in req.ref_items)
    )
    prefer_role = "fl2va" if (submode == "fl2va" or is_pure_t2v) else "ref2va"
    effective_ckpt, effective_lora = resolve_auto_checkpoint_and_lora(
        models_dir, req.checkpoint, req.lora, prefer_role
    )
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        effective_ckpt,
        *select_quant_and_lora_flags(effective_ckpt, effective_lora, vram_gb, policy, steps=req.steps, is_video=True,
                                     loras=getattr(req, "loras", None), engine=getattr(req, "engine", None)),
        "--size",
        req.size,
        "--frames",
        str(frames),
        "--audio",
        audio_arg,
        "--seed",
        str(req.seed),
    ]

    # 长视频分窗：默认关闭。原因：--window-rope local 会让每个窗口的位置编码从 0 开始，
    # 模型把每窗都当"开场"重演，导致 15 秒视频出现 5 秒内容循环（详见 h3_prompt_format 相关验证）。
    # 实测 15 秒 / 362 帧一次性渲染在 16GB 显存下峰值约 10.7GB，不 OOM，画面连贯。
    # 如需回退旧行为（显存更紧张时），在 studio_config.json 设 "long_video_window": "on"；
    # 也可在单次请求用 extra_args 显式加 --window-frames 141 --window-overlap 39 --window-rope local。
    if req.seconds > 10 and str(cfg.get("long_video_window", "off")).lower() in ("on", "true", "1"):
        cmd += ["--window-frames", "141", "--window-overlap", "39", "--window-rope", "local"]
        if policy != "quality" and _spark_supported():
            cmd += ["--spark", "on"]

    cmd += parse_extra_cli_args(req.extra_args)
    prompt = req.prompt.strip()

    # 服务端兜底（对齐 8899 comfyUI MCP 的 format_h3_ref_prompt_auto）：
    # 有参考素材时，把自由格式提示词强制整理成 H3 官方六段 —— 拆 [Shot N]、
    # 按总时长排时间戳、台词包 <d>[Chinese]、无台词镜头补静默约束。
    # 这一步同时解决长视频分窗时"每个窗口都演一遍全部内容"的循环问题：
    # 每个镜头带绝对时间戳，模型在分窗渲染时能定位到当前窗口该演哪一段。
    # 幂等：已是完整六段则原样返回。不做中译英；中文正文只告警不阻断。
    _n_refs = 0
    if submode == "multiref":
        _n_refs = sum(1 for x in req.ref_items
                      if x.strip() and not _is_video_path(x) and not _is_audio_path(x))
    elif submode == "fl2va":
        _n_refs = (1 if req.first_frame.strip() else 0) + (1 if req.last_frame.strip() else 0)
    elif req.ref_image.strip():
        _n_refs = 1
    if _n_refs > 0:
        _before = prompt
        prompt, _did_fmt = format_h3_ref_prompt_auto(prompt, duration=req.seconds, n_images=_n_refs)
        if _did_fmt:
            TASKS.log(f"提示词已按 H3 六段规范自动整理（{len(_before)} → {len(prompt)} 字符，{req.seconds}秒，{_n_refs}张参考图）")

    # 画面限定句必须无条件注入（对齐 8899 的 detail.append(_PHYSICAL_FRAME_CLAUSE)）。
    # 旧逻辑把它绑在 _did_fmt 上：完整六段提示词会直接返回 False，限定句永远不会注入，
    # H3 于是把 <d> 里的中文台词烧成画面字幕。ensure_visual_purity 幂等，重复调用安全。
    _before_purity = prompt
    prompt = ensure_visual_purity(prompt)
    if prompt != _before_purity:
        TASKS.log("已注入画面限定句：可见帧只有物理场景，台词仅属音轨（防止字幕烧录）")

    # 提交前硬拦截（对齐 8899 comfy_mcp_http.py）：
    # H3 会把六段正文里的中文（<d> 台词除外）直接烧成画面字幕。
    # 用户没明确要求字幕时，画面必须干净 —— 含中文正文一律拒绝提交，
    # 逼调用方（LibTV Agent / 网页用户）把正文改成英文，台词原文保留在 <d>[Chinese]。
    if has_cjk_outside_dialogue(prompt):
        raise RuntimeError(
            "提示词六段正文含中文（<d> 台词除外），MiniMax H3 会把中文烧成画面字幕，已阻止生成。"
            "请把 subject_definitions / summary / retention_analysis / detailed_description / "
            "overall_soundscape / non_diegetic_music 六段正文全部改写成英文；"
            "只有角色台词原文保留在 <d>[Chinese] ...</d> 里（不翻译、不改写）。"
            "若用户确实要求画面出现某个招牌/标题文字，才用英文双引号逐字写出。"
        )

    # 提交前校验（对齐 8899）：胡言乱语/乱码字幕/角色名误当台词的风险提示
    _prompt_warns = validate_h3_prompt(prompt)
    for _w in _prompt_warns:
        TASKS.log("⚠ 提示词风险：" + _w)

    if submode == "fl2va":
        help_txt = _get_tela_render_help()
        ff = req.first_frame.strip()
        lf = req.last_frame.strip()
        if not ff and not lf:
            raise RuntimeError("首尾帧模式下请至少上传一张『起始首帧图』或『结束尾帧图』。")
        if "--first-frame" in help_txt and "--last-frame" in help_txt:
            if ff:
                cmd += ["--first-frame", ff]
            if lf:
                cmd += ["--last-frame", lf]
        elif "--last-ref" in help_txt and ff and lf:
            cmd += ["--ref", f"{ff}:0.92mp", "--last-ref", f"{lf}:0.92mp"]
        else:
            if ff:
                cmd += ["--ref", f"{ff}:0.92mp"]
            if lf:
                cmd += ["--ref", f"{lf}:0.92mp"]
            if ff and lf and "fl2va" not in effective_ckpt.lower() and "<Picture" not in prompt:
                prompt = (
                    f"<Picture 1> is the exact opening frame at 0.00 seconds, transitioning smoothly until the final frame matches <Picture 2>: {prompt}"
                )
    elif submode == "multiref":
        items = [x.strip() for x in req.ref_items if x.strip()][:12]
        if not items:
            raise RuntimeError("多参模式下请至少添加 1 个参考素材（图片/视频/音频）。")
        img_count = sum(1 for x in items if not _is_video_path(x) and not _is_audio_path(x))
        mp_cap = "0.92mp" if img_count <= 2 else "0.5mp"
        for it in items:
            if _is_video_path(it) or _is_audio_path(it):
                cmd += ["--ref", it]
            else:
                cmd += ["--ref", f"{it}:{mp_cap}"]
        if "<Picture" not in prompt and "<Video" not in prompt and "<Audio" not in prompt:
            tags: list[str] = []
            p_idx, v_idx, a_idx = 0, 0, 0
            for it in items:
                if _is_video_path(it):
                    v_idx += 1
                    tags.append(f"<Video {v_idx}>")
                elif _is_audio_path(it):
                    a_idx += 1
                    tags.append(f"<Audio {a_idx}>")
                else:
                    p_idx += 1
                    tags.append(f"<Picture {p_idx}>")
            prompt = f"Using multimodal references ({', '.join(tags)}): {prompt}"
    else:
        if req.ref_image.strip():
            if "<Picture 1>" not in prompt:
                prompt = f"Animate <Picture 1>: {prompt}"
            cmd += ["--ref", f"{req.ref_image.strip()}:0.92mp"]

    pfile = _write_utf8_prompt_file("vid", prompt)
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]
    TASKS.log(f"执行有声视频渲染 (子模式={submode}, 模型={effective_ckpt}, 尺寸={req.size}, 时长={req.seconds}秒/{frames}帧) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"视频生成失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")
    return {
        "kind": "video",
        "url": f"/outputs/videos/{out_name}",
        "name": out_name,
        "prompt": prompt,
        "prompt_warnings": _prompt_warns,
    }


def _worker_gen_swap(req: SwapGenReq, cfg: dict[str, Any], vram_tier: str) -> dict[str, Any]:
    models_dir = cfg["models_dir"]
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未检测到 FFmpeg，请先在顶部『环境与模型管理』点击一键安装 FFmpeg。")

    role_p = Path(req.role_image.strip())
    guide_p = Path(req.guide_video.strip())
    if not role_p.is_file():
        raise RuntimeError(f"找不到角色参考图：{role_p}")
    if not guide_p.is_file():
        raise RuntimeError(f"找不到原动作视频：{guide_p}")

    meta = probe_media_file(guide_p)
    target_size = req.size if req.size and req.size != "auto" else meta["suggested_size"]
    w_str, h_str = target_size.split("x")
    tw, th = align32(int(w_str)), align32(int(h_str))
    target_size = f"{tw}x{th}"

    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    stem = f"swap_{ts}_{'5s' if req.duration_mode == 'preview_5s' else 'full'}"
    out_path = OUTPUT_DIR / "swaps" / f"{stem}.mp4"
    orig_ref_path = OUTPUT_DIR / "swaps" / f"{stem}_orig_ref.mp4"
    guide_input_path = OUTPUT_DIR / "cache" / f"{stem}_guide_in.mp4"

    # Step 1: Prepare synchronized original reference segment + optional adaptive soft-blur input
    time_args: list[str] = []
    if req.duration_mode == "preview_5s":
        start_s = max(0.0, float(req.start_sec))
        if meta["duration"] > 0 and start_s >= meta["duration"]:
            start_s = 0.0
        time_args = ["-ss", f"{start_s:.2f}", "-t", "5.1"]

    TASKS.log("第 1/2 步：正在使用 FFmpeg 对齐原视频帧率并执行防原脸残留预处理...")
    # Clean unblurred comparison clip (same exact cut & 24fps so side-by-side player stays frame-locked!)
    TASKS.run_cmd([
        ffmpeg,
        "-y",
        *time_args,
        "-i",
        str(guide_p),
        "-r",
        "24",
        "-vf",
        f"scale={tw}:{th}",
        "-c:v",
        "libx264",
        "-crf",
        "19",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(orig_ref_path),
    ])

    if req.blur_mode == "full_body":
        vf = f"split[main][tmp];[tmp]crop=iw*0.68:ih*0.76:iw*0.16:ih*0.10,avgblur=22[blur];[main][blur]overlay=W*0.16:H*0.10,scale={tw}:{th}"
    elif req.blur_mode == "head_only":
        vf = f"split[main][tmp];[tmp]crop=iw*0.56:ih*0.42:iw*0.22:ih*0.08,avgblur=26[blur];[main][blur]overlay=W*0.22:H*0.08,scale={tw}:{th}"
    else:
        vf = f"scale={tw}:{th}"

    rc_ff = TASKS.run_cmd([
        ffmpeg,
        "-y",
        *time_args,
        "-i",
        str(guide_p),
        "-r",
        "24",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(guide_input_path),
    ])
    if rc_ff != 0 or not guide_input_path.is_file():
        raise RuntimeError("FFmpeg 预处理原视频失败。")

    # Smart audio stream check so silent videos never crash --audio forced
    in_meta = probe_media_file(guide_input_path)
    if req.audio_mode in ("auto", "forced"):
        if in_meta["has_audio"]:
            final_audio = "forced"
        else:
            final_audio = "generate"
            TASKS.log("提示：检测到原动作视频不含音轨，已自动切换为 AI 同步配音 (generate) 防报错。")
    else:
        final_audio = req.audio_mode

    extra_imgs = [Path(p.strip()) for p in req.extra_ref_images if p.strip() and Path(p.strip()).is_file()][:6]

    # Assemble prompt (uses exact frontend preview/custom prompt when provided; otherwise builds consistently)
    custom_prompt = _unwrap_nested_swap_prompt(req.custom_prompt)
    if custom_prompt != req.custom_prompt.strip():
        TASKS.log("ℹ️ 检测到完整提示词被外层模板重复包裹，已自动解包为内层完整指令。")
    if custom_prompt.strip():
        final_prompt = custom_prompt.strip()
    elif _is_complete_prompt(req.role_desc):
        final_prompt = req.role_desc.strip()
    else:
        final_prompt = _build_swap_prompt(
            role_desc=req.role_desc,
            target_desc=req.target_desc,
            char_type=req.char_type,
            prompt_style=req.prompt_style,
            is_turnaround=req.is_turnaround,
            keep_bg=req.keep_bg,
            blur_mode=req.blur_mode,
            keep_audio=final_audio == "forced",
            extra_count=len(extra_imgs),
        )

    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(models_dir, req.checkpoint, req.lora, "ref2va")
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        final_ckpt,
        *select_quant_and_lora_flags(final_ckpt, final_lora, vram_gb, policy, steps=req.steps, is_video=True,
                                     loras=getattr(req, "loras", None), engine=getattr(req, "engine", None)),
    ]
    if req.use_codecopsd and (Path(models_dir) / "loras" / "codecopsd_minimax_h3_ref2va.safetensors").is_file():
        cmd += ["--lora", "codecopsd_minimax_h3_ref2va.safetensors:1.0:ref", "--ref-tokens", "codec"]

    img_cap = "0.92mp" if not extra_imgs else "0.6mp"
    cmd += ["--ref", f"{role_p}:{img_cap}"]
    for ep in extra_imgs:
        cmd += ["--ref", f"{ep}:0.5mp"]
    guide_mp = _resolve_guide_mp(req.guide_mp, req.char_type)
    if guide_mp:
        TASKS.log(f"参考视频精细度：guide_megapixels={guide_mp}（Tela 默认 0.23；卡通/Q版角色自动提高以保住头身比）")
    cmd += [
        "--ref",
        f"{guide_input_path}:{guide_mp}mp" if guide_mp else str(guide_input_path),
        "--size",
        target_size,
        "--audio",
        final_audio,
        "--seed",
        str(req.seed),
    ]

    if req.duration_mode == "full" or in_meta["duration"] > 8.0:
        cmd += ["--window-frames", "141", "--window-overlap", "39", "--window-rope", "local"]
        if policy != "quality" and _spark_supported():
            cmd += ["--spark", "on"]

    cmd += parse_extra_cli_args(req.extra_args)

    pfile = _write_utf8_prompt_file("swap", final_prompt)
    if "--preview" not in cmd:
        cmd += ["--preview", "on"]
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]

    TASKS.log(f"第 2/2 步：启动 Tela 极速角色替换 ({target_size}, 模式={req.duration_mode}) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"换人渲染失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")

    return {
        "kind": "swap",
        "url": f"/outputs/swaps/{out_path.name}",
        "orig_url": f"/outputs/swaps/{orig_ref_path.name}" if orig_ref_path.is_file() else "",
        "name": out_path.name,
    }


class WorkflowSaveReq(BaseModel):
    name: str
    config: dict[str, Any]


class WorkflowDeleteReq(BaseModel):
    name: str


class WorkflowResolveReq(BaseModel):
    name: str
    base: dict[str, Any] = {}  # 请求级覆盖：prompt / refs / overrides


def _workflow_resolve_payload(name: str, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """按名字把工作流预设展开成生成请求 payload。优先级：base(显式) > 预设 defaults > 引擎参数 > 自动。"""
    data = load_workflows()
    wf = data.get("workflows", {}).get(name)
    if not isinstance(wf, dict):
        raise HTTPException(status_code=404, detail=f"工作流不存在: {name}")
    base = dict(base or {})
    payload: dict[str, Any] = {}
    ckpt = wf.get("checkpoint") or "auto"
    loras = wf.get("loras") or []
    payload["checkpoint"] = base.pop("checkpoint", ckpt)
    if loras:
        payload["loras"] = base.pop("loras", loras)
    else:
        payload["lora"] = base.pop("lora", None) or wf.get("lora") or "auto"
    engine = dict(wf.get("engine") or {})
    if base.get("engine"):
        engine.update(base.pop("engine") or {})
    if engine:
        payload["engine"] = engine
    defaults = dict(wf.get("defaults") or {})
    for k, v in defaults.items():
        payload[k] = v
    # base 剩余字段（prompt / refs / steps / seed / seconds / overrides 等）显式覆盖
    for k, v in base.items():
        if k in ("overrides",):
            continue
        payload[k] = v
    ov = base.get("overrides") or {}
    if isinstance(ov, dict):
        for k, v in ov.items():
            payload[k] = v
    payload.pop("engine", None) if not payload.get("engine") else None
    return payload


@app.get("/api/workflows")
def api_workflows_list() -> dict[str, Any]:
    return load_workflows()


@app.post("/api/workflows/save")
def api_workflows_save(req: WorkflowSaveReq) -> dict[str, Any]:
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="工作流名不能为空")
    data = load_workflows()
    data.setdefault("workflows", {})[req.name.strip()] = req.config
    save_workflows(data)
    return {"ok": True, "name": req.name.strip(), "workflows": data}


@app.post("/api/workflows/delete")
def api_workflows_delete(req: WorkflowDeleteReq) -> dict[str, Any]:
    data = load_workflows()
    if req.name in data.get("workflows", {}):
        del data["workflows"][req.name]
        save_workflows(data)
    return {"ok": True, "name": req.name, "workflows": data}


@app.post("/api/workflows/resolve")
def api_workflows_resolve(req: WorkflowResolveReq) -> dict[str, Any]:
    payload = _workflow_resolve_payload(req.name, req.base)
    kind = str(payload.get("kind") or "").lower()
    if not kind:
        wf = load_workflows().get("workflows", {}).get(req.name, {})
        kind = str(wf.get("kind") or "video").lower()
    valid = {"image": "/api/generate/image", "video": "/api/generate/video", "swap": "/api/generate/swap"}
    endpoint = valid.get(kind, "/api/generate/video")
    return {"ok": True, "name": req.name, "kind": kind, "endpoint": endpoint, "payload": payload}


def _apply_workflow_to_req(req) -> None:
    """若请求带 workflow 名，用预设展开覆盖 req 字段（显式字段优先）。"""
    name = getattr(req, "workflow", "") or ""
    if not name:
        return
    wf = load_workflows().get("workflows", {}).get(name)
    if not isinstance(wf, dict):
        raise HTTPException(status_code=404, detail=f"工作流不存在: {name}")
    engine = dict(wf.get("engine") or {})
    if engine:
        req.engine = engine
    if wf.get("checkpoint") and req.checkpoint in ("auto", "", None):
        req.checkpoint = wf["checkpoint"]
    if wf.get("loras") and not req.loras:
        req.loras = wf["loras"]
    elif wf.get("lora") and req.lora in ("auto", "none", "", None):
        req.lora = wf["lora"]
    given = req.model_fields_set if hasattr(req, "model_fields_set") else set()
    for k, v in (wf.get("defaults") or {}).items():
        if k not in given and hasattr(req, k):
            setattr(req, k, v)
    TASKS.log(f"🔧 应用工作流预设「{name}」：主模型={req.checkpoint} LoRA数={len(req.loras)} 引擎参数={engine}")


@app.post("/api/generate/image")
def api_gen_image(req: ImageGenReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    _apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    refs = list(req.ref_images or []) + ([req.ref_image] if req.ref_image else [])
    queue_entry = {
        "label": "生成超清图像", "kind": "image", "source": source,
        "payload": {"workflow": req.workflow, "prompt": req.prompt, "refs": refs},
        "params": {"workflow": req.workflow, "prompt": req.prompt, "size": req.megapixels,
                   "aspect": req.aspect, "seed": req.seed, "refs": refs},
    }
    TASKS.start_task("generate", "生成超清图像", _worker_gen_image, req, cfg, doc["vram_total_gb"],
                     queue_entry=queue_entry)
    return {"ok": True}


@app.post("/api/generate/video")
def api_gen_video(req: VideoGenReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    # 提交前校验素材：缺文件直接 400 拒绝，不占显存、不产生注定失败的任务
    missing = _missing_material_paths(_req_material_paths(req))
    if missing:
        raise HTTPException(status_code=400, detail="素材缺失，无法生成：" + "；".join(missing) + "。请重新上传或在原路径放回该文件后再试。")
    _apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    refs = list(req.ref_items or []) + ([req.ref_image] if req.ref_image else [])
    title = f"生成 {req.seconds} 秒有声视频"
    queue_entry = {
        "label": title, "kind": "video", "source": source,
        "payload": {"workflow": req.workflow, "prompt": req.prompt, "refs": refs},
        "params": {"workflow": req.workflow, "prompt": req.prompt, "seconds": req.seconds,
                   "size": req.size, "steps": req.steps, "seed": req.seed, "refs": refs},
    }
    TASKS.start_task("generate", title, _worker_gen_video, req, cfg, doc["vram_total_gb"],
                     queue_entry=queue_entry)
    return {"ok": True}


# ==============================================================================
# Batch Queue API（单 GPU 串行队列）
# ==============================================================================
class BatchJobReq(BaseModel):
    label: str = ""                  # 场景名
    workflow: str = "pika_2step"     # 工作流预设名
    kind: str = ""                   # image | video；留空时按工作流预设的 kind 推断，默认 video
    prompt: str = ""
    refs: list[str] = []             # 参考图绝对路径
    overrides: dict[str, Any] = {}   # seconds/size/steps/seed 等，优先级最高


class BatchSubmitReq(BaseModel):
    jobs: list[BatchJobReq]
    on_error: str = "continue"       # continue | stop


def _batch_job_kind(job: BatchJobReq) -> str:
    """推断批量任务类型：显式 kind 优先 → 工作流预设 kind → 默认 video。

    生图（image）走自然语言提示词，不套视频的 H3 六段 / 中文正文拦截规则。
    """
    explicit = str(getattr(job, "kind", "") or "").strip().lower()
    if explicit in ("image", "img", "图片", "生图", "photo", "picture"):
        return "image"
    if explicit in ("video", "视频", "vid", "clip"):
        return "video"
    wf = load_workflows().get("workflows", {}).get(job.workflow or "")
    if isinstance(wf, dict):
        wf_kind = str(wf.get("kind") or "").strip().lower()
        if wf_kind in ("image", "img", "photo", "picture"):
            return "image"
    return "video"


def _request_source(request: Request) -> str:
    """识别任务触发来源：mcp（外部 Agent / MCP 客户端）或 local（本软件前端）。

    优先级：
    1) 显式 X-Tela-Source 头（两套 MCP 桥接都会带 mcp）—— 最可靠；
    2) 无头时按 User-Agent 兜底：浏览器前端（Mozilla/Chrome/Edge/Firefox）
       归为 local；python-requests / curl / aiohttp / 各类 SDK 等程序化
       客户端归为 mcp。这样即使第三方/旧版 MCP 客户端没带头也不会误判；
    3) 都取不到时归为 local（保守）。

    「本地」严格指在当前软件前端页面直接操作，其它一律算外部触发。
    """
    try:
        val = str(request.headers.get("X-Tela-Source") or "").strip().lower()
        if val in ("mcp", "libtv", "agent"):
            return "mcp"
        if val in ("local", "web", "frontend"):
            return "local"
        ua = str(request.headers.get("User-Agent") or "").lower()
        if ua:
            # 浏览器前端 = 本地操作
            if (ua.startswith("mozilla/") or "chrome/" in ua or "edg/" in ua
                    or "firefox/" in ua or "safari/" in ua or "webkit/" in ua):
                return "local"
            # 其它程序化客户端（python-requests / urllib / curl / SDK / MCP）= 外部触发
            return "mcp"
    except Exception:
        pass
    return "local"


def _result_file_exists(result: Any) -> bool:
    """成片源文件是否仍存在：result.url 形如 /outputs/videos/xxx.mp4。"""
    if not isinstance(result, dict):
        return False
    url = str(result.get("url") or "")
    if not url.startswith("/outputs/"):
        return False
    rel = url[len("/outputs/"):]
    if not rel or ".." in rel:
        return False
    try:
        return (OUTPUT_DIR / rel).is_file()
    except OSError:
        return False


def _batch_public_state(st: dict[str, Any] | None) -> dict[str, Any]:
    if not st:
        return {"batch_id": "", "status": "idle", "items": [], "total": 0}
    items = []
    for it in st.get("items", []):
        result = it.get("result")
        items.append({
            "id": it.get("id", ""), "index": it.get("index", 0), "label": it.get("label", ""),
            "workflow": it.get("payload", {}).get("workflow", ""),
            "status": it.get("status", "waiting"), "error": it.get("error", ""),
            "elapsed": it.get("elapsed", 0), "result": result,
            "result_exists": _result_file_exists(result),
            "params": it.get("params", {}), "retry_of": it.get("retry_of", ""),
            "progress": int(it.get("progress") or 0),
            "progress_stage": it.get("progress_stage", ""),
            "source": it.get("source", "unknown"),
            "kind": it.get("kind", "") or it.get("payload", {}).get("kind", ""),
        })
    return {
        "batch_id": st.get("batch_id", ""), "status": st.get("status", "running"),
        "total": len(items), "items": items,
        "created_at": st.get("created_at", ""), "finished_at": st.get("finished_at", ""),
        "on_error": st.get("on_error", "continue"),
    }


@app.post("/api/batch/submit")
def api_batch_submit(req: BatchSubmitReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    if not req.jobs:
        raise HTTPException(status_code=400, detail="任务列表不能为空")
    if len(req.jobs) > 100:
        raise HTTPException(status_code=400, detail="单次最多 100 个任务")
    if TASKS.running or TASKS.pending or (TASKS.batch_state and TASKS.batch_state.get("status") == "running"):
        raise HTTPException(status_code=409, detail="当前有批次正在执行，请等待完成或先停止")
    batch_id = datetime.datetime.now().strftime("B%m%d_%H%M%S") + f"_{os.getpid() % 1000:03d}"
    items: list[dict[str, Any]] = []
    pending: deque[dict[str, Any]] = deque()
    # 提交前统一校验素材：汇总全部缺失项，一次性返回，避免排队后才发现缺文件
    material_errors: list[str] = []
    for i, job in enumerate(req.jobs):
        miss = _missing_material_paths(list(job.refs or []))
        if miss:
            material_errors.append(f"第 {i + 1} 个任务（{job.label or '未命名'}）：" + "；".join(miss))
    if material_errors:
        raise HTTPException(status_code=400, detail="素材缺失，无法提交批次：\n" + "\n".join(material_errors) + "\n请重新上传或在原路径放回文件后再试。")
    for i, job in enumerate(req.jobs):
        if not (job.prompt or "").strip():
            raise HTTPException(status_code=400, detail=f"第 {i + 1} 个任务缺少提示词")
        kind = _batch_job_kind(job)
        payload: dict[str, Any] = {
            "workflow": job.workflow, "prompt": job.prompt, "kind": kind,
            "refs": job.refs, "overrides": dict(job.overrides or {}),
        }
        # 显式参数展开到顶层（overrides 优先级最高）
        for k, v in (job.overrides or {}).items():
            payload[k] = v
        entry = {
            "id": TASKS._new_job_id(), "index": i + 1,
            "label": job.label or f"任务 {i + 1}", "kind": kind,
            "source": source,
            "status": "waiting", "payload": payload,
            "params": {
                "workflow": job.workflow, "seconds": (job.overrides or {}).get("seconds", 5),
                "size": (job.overrides or {}).get("size", ""), "steps": (job.overrides or {}).get("steps", ""),
                "seed": (job.overrides or {}).get("seed", ""),
                "refs": job.refs, "prompt": job.prompt,
            },
        }
        items.append(entry)
        pending.append({"id": entry["id"], "index": i + 1, "label": entry["label"],
                        "kind": kind, "payload": payload, "cancelled": False})
    state = {
        "batch_id": batch_id, "status": "running", "on_error": req.on_error,
        "created_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "finished_at": "", "items": items,
    }
    with TASKS._batch_lock:
        TASKS.batch_state = state
        TASKS.pending = pending
        TASKS._save_batch_state()
    TASKS._pump_batch()
    return {"ok": True, "batch_id": batch_id, "total": len(items)}


@app.get("/api/batch/status")
def api_batch_status(batch_id: str = "") -> dict[str, Any]:
    with TASKS._batch_lock:
        if batch_id:
            st = TASKS.batch_history.get(batch_id)
            # 内存没有则从磁盘补载（兼容中台重启 / 历史批次未预热）
            if not st:
                disk_st = TASKS._load_batch_state_from_disk(batch_id)
                if disk_st:
                    TASKS.batch_history[batch_id] = disk_st
                    st = disk_st
            if st and batch_id != (TASKS.batch_state or {}).get("batch_id", ""):
                return _batch_public_state(st)
            st = TASKS.batch_state if (TASKS.batch_state or {}).get("batch_id") == batch_id else st
        else:
            st = TASKS.batch_state
    return _batch_public_state(st)


@app.get("/api/batch/list")
def api_batch_list(
    page: int = 1, page_size: int = 50,
    status: str = "", q: str = "",
) -> dict[str, Any]:
    """历史批次列表：分页 + 状态筛选 + 关键词搜索（批次号/标签/提示词）。"""
    page = max(1, page)
    page_size = max(1, min(page_size, 200))
    cur_bid = (TASKS.batch_state or {}).get("batch_id", "")
    with TASKS._batch_lock:
        batches = []
        for bid, st in TASKS.batch_history.items():
            pub = _batch_public_state(st)
            items = pub.get("items", [])
            done = sum(1 for it in items if it.get("status") == "done")
            failed = sum(1 for it in items if it.get("status") == "failed")
            cancelled = sum(1 for it in items if it.get("status") == "cancelled")
            row = {
                "batch_id": bid, "status": pub["status"], "total": pub["total"],
                "done": done, "failed": failed, "cancelled": cancelled,
                "created_at": pub.get("created_at", ""), "finished_at": pub.get("finished_at", ""),
                "is_current": bid == cur_bid,
            }
            if status and row["status"] != status:
                continue
            if q:
                hay = (bid + " " + " ".join(str(it.get("label", "")) for it in items)
                       + " " + " ".join(str((it.get("params") or {}).get("prompt", "")) for it in items)).lower()
                if q.lower() not in hay:
                    continue
            batches.append(row)
    batches.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    total = len(batches)
    start = (page - 1) * page_size
    return {
        "batches": batches[start:start + page_size],
        "total": total, "page": page, "page_size": page_size,
        "has_more": start + page_size < total,
    }


@app.post("/api/batch/cancel")
def api_batch_cancel(req: dict[str, Any] | None = None) -> dict[str, Any]:
    body = req or {}
    return TASKS._batch_cancel(str(body.get("job_id") or ""))


@app.post("/api/batch/retry")
def api_batch_retry(request: Request, req: dict[str, Any] | None = None) -> dict[str, Any]:
    body = req or {}
    ids = body.get("job_ids") or ([body["job_id"]] if body.get("job_id") else [])
    source = _request_source(request)
    return TASKS._batch_retry([str(x) for x in ids], source=source)


@app.post("/api/batch/item/delete")
def api_batch_item_delete(req: dict[str, Any] | None = None) -> dict[str, Any]:
    """从队列/历史批次移除单个任务（不删源文件）。"""
    body = req or {}
    return TASKS._batch_delete_item(
        str(body.get("job_id") or ""), str(body.get("batch_id") or "")
    )


@app.post("/api/generate/swap")
def api_gen_swap(req: SwapGenReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    _apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    label = "极速换人 (5秒试片)" if req.duration_mode == "preview_5s" else "极速换人 (一镜到底全长)"
    refs = [x for x in [req.role_image, req.guide_video] if x]
    queue_entry = {
        "label": label, "kind": "video", "source": source,
        "payload": {"workflow": req.workflow, "prompt": req.custom_prompt or req.role_desc, "refs": refs},
        "params": {"workflow": req.workflow, "prompt": req.custom_prompt or req.role_desc, "refs": refs},
    }
    TASKS.start_task("generate", label, _worker_gen_swap, req, cfg, doc["vram_total_gb"],
                     queue_entry=queue_entry)
    return {"ok": True}


# ==============================================================================
# Standalone Window Launcher & Entrypoint
# ==============================================================================
def _find_free_port(preferred: int = 17860) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def _open_app_window(url: str) -> None:
    time.sleep(1.2)
    if os.name == "nt":
        browser_candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe",
        ]
        for b in browser_candidates:
            if b.is_file():
                try:
                    subprocess.Popen([str(b), f"--app={url}", "--window-size=1360,900"])
                    return
                except Exception:
                    pass
    webbrowser.open(url)


def main() -> None:
    import uvicorn

    port = _find_free_port(17860)
    url = f"http://127.0.0.1:{port}"
    print(f"\n========================================================")
    print(f"  Tela 创作中台已启动：{url}")
    print(f"  (请保持此后台黑框开启，关闭界面窗口即可退出使用)")
    print(f"========================================================\n")
    if os.environ.get("TELA_NO_BROWSER") != "1":
        threading.Thread(target=_open_app_window, args=(url,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
