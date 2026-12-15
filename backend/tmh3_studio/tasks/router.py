# -*- coding: utf-8 -*-
"""tasks.router — split from legacy studio/app.py."""
from __future__ import annotations

from collections import deque
import datetime
from typing import Any

from fastapi import HTTPException, Request
from tmh3_studio.core.config import load_config
from tmh3_studio.engine.doctor import run_tela_doctor
from tmh3_studio.engine.workers import _worker_gen_image, _worker_gen_swap, _worker_gen_video
from tmh3_studio.tasks.schemas import BatchSubmitReq, ImageGenReq, SwapGenReq, SwapPromptPreviewReq, VideoGenReq
from tmh3_studio.tasks.manager import TASKS
from tmh3_studio.tasks.materials import _missing_material_paths, _req_material_paths
from tmh3_studio.tasks.runner import _batch_job_kind, _batch_public_state, _request_source
from tmh3_studio.workflows.service import _apply_workflow_to_req
from fastapi import APIRouter
from tmh3_studio.responses import BatchListResponse, BatchState, TaskState

router = APIRouter()

@router.get("/api/task", response_model=TaskState, response_model_exclude_unset=True)
def api_task_state() -> dict[str, Any]:
    return {
        "running": TASKS.running,
        "task_type": TASKS.task_type,
        "title": TASKS.title,
        "progress_text": TASKS.progress_text,
        "last_error": TASKS.last_error,
        "last_result": TASKS.last_result,
    }


@router.post("/api/task/cancel")
def api_task_cancel() -> dict[str, Any]:
    TASKS.cancel()
    return {"ok": True}


@router.post("/api/generate/image")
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


@router.post("/api/generate/video")
def api_gen_video(req: VideoGenReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    if req.video_submode == "extend":
        # 视频续写：版本不够直接 400（前端已灰掉，这里兜住 MCP / 脚本调用）；作品库 URL 换成本地路径
        from tmh3_studio.engine.extend import resolve_extend_source
        from tmh3_studio.engine.version import EXTEND_MIN_TELA, capabilities

        caps = capabilities()
        if not caps.extend:
            raise HTTPException(status_code=400, detail=f"视频续写需要 tela ≥ {EXTEND_MIN_TELA}，当前为 {caps.version or '未知版本'}，请先升级 tela")
        if not req.extend_video.strip():
            raise HTTPException(status_code=400, detail="请先选择或上传要续写的原视频")
        try:
            req.extend_video = resolve_extend_source(req.extend_video)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
    title = f"续写 {req.seconds} 秒视频" if req.video_submode == "extend" else f"生成 {req.seconds} 秒有声视频"
    if req.video_submode == "extend":
        refs = [req.extend_video]
    queue_entry = {
        "label": title, "kind": "video", "source": source,
        "payload": {"workflow": req.workflow, "prompt": req.prompt, "refs": refs},
        "params": {"workflow": req.workflow, "prompt": req.prompt, "seconds": req.seconds,
                   "size": req.size, "steps": req.steps, "seed": req.seed, "refs": refs},
    }
    TASKS.start_task("generate", title, _worker_gen_video, req, cfg, doc["vram_total_gb"],
                     queue_entry=queue_entry)
    return {"ok": True}


@router.post("/api/batch/submit")
def api_batch_submit(req: BatchSubmitReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    if not req.jobs:
        raise HTTPException(status_code=400, detail="任务列表不能为空")
    if len(req.jobs) > 100:
        raise HTTPException(status_code=400, detail="单次最多 100 个任务")
    if TASKS.running or TASKS.pending or (TASKS.batch_state and TASKS.batch_state.get("status") == "running"):
        raise HTTPException(status_code=409, detail="当前有批次正在执行，请等待完成或先停止")
    batch_id = TASKS._new_batch_id()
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


@router.get("/api/batch/status", response_model=BatchState, response_model_exclude_unset=True)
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


@router.get("/api/batch/list", response_model=BatchListResponse, response_model_exclude_unset=True)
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


@router.post("/api/batch/cancel")
def api_batch_cancel(req: dict[str, Any] | None = None) -> dict[str, Any]:
    body = req or {}
    return TASKS._batch_cancel(str(body.get("job_id") or ""))


@router.post("/api/batch/retry")
def api_batch_retry(request: Request, req: dict[str, Any] | None = None) -> dict[str, Any]:
    body = req or {}
    ids = body.get("job_ids") or ([body["job_id"]] if body.get("job_id") else [])
    source = _request_source(request)
    return TASKS._batch_retry([str(x) for x in ids], source=source)


@router.post("/api/batch/item/delete")
def api_batch_item_delete(req: dict[str, Any] | None = None) -> dict[str, Any]:
    """从队列/历史批次移除单个任务（不删源文件）。"""
    body = req or {}
    return TASKS._batch_delete_item(
        str(body.get("job_id") or ""), str(body.get("batch_id") or "")
    )


@router.post("/api/swap/preview-prompt")
def api_swap_preview_prompt(req: SwapPromptPreviewReq) -> dict[str, Any]:
    """按当前表单拼出提交时会用的提示词（不访问模型、不排队）。"""
    from tmh3_studio.engine.swap_prompt import _build_swap_prompt
    from tmh3_studio.engine.viggle import VIGGLE_MAX_PICTURES, build_viggle_prompt

    if (req.swap_engine or "").lower() == "viggle":
        prompt = build_viggle_prompt(
            role_desc=req.role_desc, target_desc=req.target_desc, char_type=req.char_type,
            is_turnaround=req.is_turnaround, keep_bg=req.keep_bg, has_audio=req.audio_mode != "none",
            extra_count=max(0, min(req.extra_count, VIGGLE_MAX_PICTURES - 1)), pin_frame=req.pin_frame,
        )
    else:
        prompt = _build_swap_prompt(
            role_desc=req.role_desc, target_desc=req.target_desc, char_type=req.char_type,
            prompt_style=req.prompt_style, is_turnaround=req.is_turnaround, keep_bg=req.keep_bg,
            blur_mode=req.blur_mode, keep_audio=req.audio_mode in ("auto", "forced"),
            extra_count=max(0, min(req.extra_count, 6)),
        )
    return {"ok": True, "prompt": prompt}


@router.post("/api/generate/swap")
def api_gen_swap(req: SwapGenReq, request: Request) -> dict[str, Any]:
    source = _request_source(request)
    _apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise HTTPException(status_code=400, detail="请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    label = "极速换人 (5秒试片)" if req.duration_mode == "preview_5s" else "极速换人 (一镜到底全长)"
    if (req.swap_engine or "").lower() == "viggle":
        label = "Viggle 换人 (5秒试片)" if req.duration_mode == "preview_5s" else "Viggle 换人 (全长)"
    refs = [x for x in [req.role_image, req.guide_video] if x]
    queue_entry = {
        "label": label, "kind": "video", "source": source,
        "payload": {"workflow": req.workflow, "prompt": req.custom_prompt or req.role_desc, "refs": refs},
        "params": {"workflow": req.workflow, "prompt": req.custom_prompt or req.role_desc, "refs": refs},
    }
    TASKS.start_task("generate", label, _worker_gen_swap, req, cfg, doc["vram_total_gb"],
                     queue_entry=queue_entry)
    return {"ok": True}
