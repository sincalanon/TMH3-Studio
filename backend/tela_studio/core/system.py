# -*- coding: utf-8 -*-
"""core.system — split from legacy studio/app.py."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import site
import subprocess
import sys
import time
from typing import Any

from tela_studio.core.config import load_config
from tela_studio.core.paths import BIN_DIR, ROOT_DIR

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
