# -*- coding: utf-8 -*-
"""setup.router — split from legacy studio/app.py."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
from typing import Any

from fastapi import HTTPException
from tmh3_studio.core.config import load_config, save_config
from tmh3_studio.core.system import set_persistent_env_models
from tmh3_studio.engine.model_registry import flatten_subfolders_with_hardlinks, scan_models_directory
from tmh3_studio.responses import HardwareReport
from tmh3_studio.setup.hardware import hardware_report
from tmh3_studio.setup.schemas import ComfySetupReq, DownloadReq, NewbieBootstrapReq, NewbieSetupReq, QuantizeReq
from tmh3_studio.setup.service import resolve_comfy_models_dir, try_copy_cublas_from_paths, worker_download_models, worker_fix_all_env, worker_fix_cublas, worker_fix_ffmpeg, worker_quantize_int4
from tmh3_studio.tasks.manager import TASKS
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/setup/hardware", response_model=HardwareReport, response_model_exclude_unset=True)
def api_setup_hardware() -> dict[str, Any]:
    """首次配置向导第 1 步：显卡 / 显存档位 / 内存 / tela / 运行库 / 推荐模型与参数上限。"""
    return hardware_report()


@router.post("/api/pick-folder")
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


@router.post("/api/setup-comfyui")
def api_setup_comfyui(req: ComfySetupReq) -> dict[str, Any]:
    if not req.path.strip():
        raise HTTPException(status_code=400, detail="请先选择或输入你的 ComfyUI 目录路径")
    models_dir = resolve_comfy_models_dir(req.path)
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
    copied_from = try_copy_cublas_from_paths([r for r in search_roots if str(r)])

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


@router.post("/api/setup-newbie")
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


@router.post("/api/fix-cublas")
def api_fix_cublas() -> dict[str, Any]:
    TASKS.start_task("env_fix", "自动补齐 CUDA 12 全套运行库", worker_fix_cublas)
    return {"ok": True}


@router.post("/api/fix-ffmpeg")
def api_fix_ffmpeg() -> dict[str, Any]:
    TASKS.start_task("env_fix", "自动配置免安装 FFmpeg 音视频组件", worker_fix_ffmpeg)
    return {"ok": True}


@router.post("/api/fix-all-env")
def api_fix_all_env() -> dict[str, Any]:
    TASKS.start_task("env_fix", "一键自动补齐 CUDA 12 运行库与 FFmpeg", worker_fix_all_env)
    return {"ok": True}


@router.post("/api/download-models")
def api_download_models(req: DownloadReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先完成模型存放目录设置")
    mdir = Path(cfg["models_dir"])
    TASKS.start_task("download", f"环境自检 + 智能双源下载 ({len(req.model_ids)} 项模型)", worker_download_models, req.model_ids, mdir)
    return {"ok": True}


@router.post("/api/oneclick-bootstrap")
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
    if bundle in ("auto", "newbie_ms"):
        # 8G 以内显卡方向：一键配齐一律装 INT4 全家桶；旧的 newbie_ms（24G+ INT8）仍接受，按 INT4 处理
        bundle = "newbie_lite"

    scan = scan_models_directory(models_dir)
    missing_ids = [
        item["id"]
        for item in scan["catalog"]
        if bundle in item.get("required_for", []) and not item.get("installed")
    ]
    bundle_label = {"newbie_lite": "8G 以内显卡 INT4 全家桶", "image_only": "超清生图极简包"}.get(bundle, "轻量 INT4 全家桶")
    TASKS.start_task(
        "download",
        f"一键全自动配齐：CUDA 12 + FFmpeg + {bundle_label}",
        worker_download_models,
        missing_ids,
        models_dir,
    )
    return {"ok": True, "models_dir": str(models_dir), "bundle": bundle, "queued_models": len(missing_ids)}


@router.post("/api/quantize-int4")
def api_quantize_int4(req: QuantizeReq) -> dict[str, Any]:
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="尚未配置模型目录")
    TASKS.start_task(
        "quantize",
        f"本机压制极速 INT4 权重 ({req.dst_filename})",
        worker_quantize_int4,
        Path(cfg["models_dir"]),
        req.src_checkpoint,
        req.dst_filename,
    )
    return {"ok": True}
