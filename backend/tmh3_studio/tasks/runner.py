# -*- coding: utf-8 -*-
"""tasks.runner — split from legacy studio/app.py."""
from __future__ import annotations

from typing import Any

from fastapi import Request
from tmh3_studio.core.config import load_config, load_workflows
from tmh3_studio.core.paths import OUTPUT_DIR
from tmh3_studio.engine.doctor import run_tela_doctor
from tmh3_studio.engine.workers import worker_gen_image, worker_gen_video
from tmh3_studio.tasks.schemas import BatchJobReq, ImageGenReq, VideoGenReq
from tmh3_studio.tasks.manager import BatchSkipped
from tmh3_studio.tasks.materials import assert_materials_present
from tmh3_studio.workflows.service import apply_workflow_to_req

def run_batch_generation(job: dict[str, Any]) -> dict[str, Any]:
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
        assert_materials_present(req, batch=True)
        apply_workflow_to_req(req)
        cfg = load_config()
        if not cfg.get("models_dir"):
            raise BatchSkipped("请先配置模型目录")
        doc = run_tela_doctor(cfg["models_dir"])
        return worker_gen_image(req, cfg, doc["vram_total_gb"])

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
    assert_materials_present(req, batch=True)
    # 完全复用正式生成路径：预设展开 → 配置校验 → 引擎 worker（含提示词转换/中文拦截）
    apply_workflow_to_req(req)
    cfg = load_config()
    if not cfg.get("models_dir"):
        raise BatchSkipped("请先配置模型目录")
    doc = run_tela_doctor(cfg["models_dir"])
    return worker_gen_video(req, cfg, doc["vram_total_gb"])


def batch_job_kind(job: BatchJobReq) -> str:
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


def request_source(request: Request) -> str:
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


def batch_public_state(st: dict[str, Any] | None) -> dict[str, Any]:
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


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_batch_job_kind = batch_job_kind
_batch_public_state = batch_public_state
_request_source = request_source
