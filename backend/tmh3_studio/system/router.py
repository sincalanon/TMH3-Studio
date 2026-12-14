# -*- coding: utf-8 -*-
"""system.router — split from legacy studio/app.py."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import queue
import subprocess
from typing import Any

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from tmh3_studio.core.config import load_config
from tmh3_studio.core.paths import BIN_DIR, DEBUG_LOG_FILE, ROOT_DIR, TELA_EXE
from tmh3_studio.core.system import check_cuda_runtime_details, find_tool, get_host_ram_gb, inspect_nvidia_driver, list_windows_drives
from tmh3_studio.engine.doctor import run_tela_doctor
from tmh3_studio.engine.model_registry import scan_models_directory
from tmh3_studio.llm.service import _llm_configured
from tmh3_studio.system.service import clean_generated_cache, collect_performance
from tmh3_studio.tasks.manager import TASKS
from fastapi import APIRouter
from tmh3_studio.responses import EngineCapabilities, PerformanceResponse, StatusResponse

router = APIRouter()

@router.get("/api/status", response_model=StatusResponse, response_model_exclude_unset=True)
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


@router.get("/api/performance", response_model=PerformanceResponse, response_model_exclude_unset=True)
def api_performance() -> dict[str, Any]:
    """顶栏性能条实时数据：CPU / 内存 / 显存。"""
    return collect_performance()


@router.post("/api/cache/clean")
def api_cache_clean() -> dict[str, Any]:
    """清理生成缓存（outputs/cache + .tmp/.part），不动作品文件。"""
    try:
        return clean_generated_cache()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"清理缓存失败：{exc}")


@router.post("/api/models/unload")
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


@router.get("/api/_diag")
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


@router.get("/api/logs/full")
def api_logs_full() -> dict[str, Any]:
    return {"lines": list(TASKS.history), "log_file": str(DEBUG_LOG_FILE)}


@router.get("/api/logs/stream")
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


@router.get("/api/engine/version", response_model=EngineCapabilities, response_model_exclude_unset=True)
def api_engine_version(refresh: bool = False) -> dict[str, Any]:
    """本机 tela 版本、C ABI 与按版本区分的能力（新增接口，不影响旧 /api/* 路径）。"""
    from tmh3_studio.engine.version import capabilities, detect_tela_version

    v = detect_tela_version(refresh=refresh)
    return {"ok": True, "source": v.source, **capabilities(v).to_dict()}
