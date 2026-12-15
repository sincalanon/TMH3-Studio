"""TMH3 Studio 的 MCP 桥接服务。

把本机创作中台 (默认 http://127.0.0.1:17860) 的 HTTP 接口暴露成 MCP 工具，
通过 stdio 运行，供 WorkBuddy / Claude Desktop 等 MCP 客户端调用。

启动：python studio/mcp_server.py
环境变量：TMH3_STUDIO_URL 可覆盖中台地址；TELA_MCP_WAIT_DEFAULT 可覆盖默认等待秒数。
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

import requests
from mcp.server.fastmcp import FastMCP

BASE_URL = os.environ.get("TMH3_STUDIO_URL", "http://127.0.0.1:17860").rstrip("/")
HTTP_TIMEOUT = 20
WAIT_DEFAULT = int(os.environ.get("TELA_MCP_WAIT_DEFAULT", "420"))
# 来源标识：所有经本 MCP 桥接发出的请求都带此头，中台据此把任务标记为
# 「MCP 触发」而非「本地触发」。与本仓 tela_mcp_bridge.py 保持一致。
REQUEST_HEADERS = {"X-Tela-Source": "mcp"}

mcp = FastMCP("TMH3 Studio")


def _get(path: str) -> Dict[str, Any]:
    resp = requests.get(BASE_URL + path, headers=REQUEST_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _post(path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    resp = requests.post(BASE_URL + path, json=payload, headers=REQUEST_HEADERS, timeout=HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _wait_task(wait_seconds: int) -> Dict[str, Any]:
    """轮询生成任务直到结束，返回最终结果与最后进度。"""
    deadline = time.time() + max(1, wait_seconds)
    last_progress = ""
    while time.time() < deadline:
        data = _get("/api/task")
        last_progress = str(data.get("progress_text") or "")
        if not data.get("running"):
            if data.get("last_error"):
                return {
                    "ok": False,
                    "error": data["last_error"],
                    "progress": last_progress,
                }
            return {
                "ok": True,
                "result": data.get("last_result"),
                "progress": last_progress,
            }
        time.sleep(1.5)
    return {
        "ok": False,
        "error": "等待超时，任务可能仍在运行；用 tela_task 查看进度",
        "progress": last_progress,
    }


def _start(payload: Dict[str, Any], endpoint: str, wait_seconds: int) -> Dict[str, Any]:
    if _get("/api/task").get("running"):
        return {
            "ok": False,
            "error": "中台已有任务在运行，请先等待完成或调用 tela_cancel 取消",
        }
    _post(endpoint, payload)
    return _wait_task(wait_seconds)


@mcp.tool()
def tela_status() -> Dict[str, Any]:
    """查看中台整体状态：tela 主程序是否就绪、显卡、模型目录、CUDA/FFmpeg、当前配置。"""
    return _get("/api/status")


@mcp.tool()
def tela_models() -> Dict[str, Any]:
    """列出当前模型目录里已安装和缺失的 H3 模型。"""
    status = _get("/api/status")
    catalog = status.get("models", {}).get("catalog", [])
    return {
        "models_dir": status.get("config", {}).get("models_dir"),
        "installed": [
            {"id": m["id"], "name": m["name"], "file": m.get("matched_file")}
            for m in catalog
            if m.get("installed")
        ],
        "missing": [
            {"id": m["id"], "name": m["name"], "size_gb": m.get("size_gb")}
            for m in catalog
            if not m.get("installed")
        ],
    }


@mcp.tool()
def tela_task() -> Dict[str, Any]:
    """查看当前生成任务的运行状态、进度和最近一次结果。"""
    return _get("/api/task")


@mcp.tool()
def tela_cancel() -> Dict[str, Any]:
    """取消当前正在运行的生成任务。"""
    return _post("/api/task/cancel", {})


@mcp.tool()
def tela_logs(lines: int = 80) -> Dict[str, Any]:
    """读取中台最近的运行日志，用于排查报错。lines 表示返回最后多少行。"""
    data = _get("/api/logs/full")
    all_lines = data.get("lines", [])
    return {
        "log_file": data.get("log_file"),
        "lines": all_lines[-max(1, lines) :],
    }


@mcp.tool()
def tela_gallery(limit: int = 20) -> Dict[str, Any]:
    """列出已生成的作品（图片、视频、换人），按时间倒序。"""
    data = _get("/api/gallery")
    items = data.get("items", [])
    return {"count": len(items), "items": items[: max(1, limit)]}


@mcp.tool()
def tela_generate_image(
    prompt: str,
    aspect: str = "9:16",
    megapixels: str = "4mp",
    ref_images: Optional[List[str]] = None,
    checkpoint: str = "auto",
    steps: int = 0,
    seed: int = -1,
    extra_args: str = "",
    wait_seconds: int = WAIT_DEFAULT,
) -> Dict[str, Any]:
    """生成超清图片并等待完成。aspect 可选 9:16/16:9/3:4/1:1；megapixels 可选 4mp/8mp/16mp；ref_images 为参考图绝对路径列表（最多 9 张）。"""
    payload = {
        "prompt": prompt,
        "aspect": aspect,
        "megapixels": megapixels,
        "ref_images": ref_images or [],
        "checkpoint": checkpoint,
        "steps": steps,
        "seed": seed,
        "extra_args": extra_args,
    }
    return _start(payload, "/api/generate/image", wait_seconds)


@mcp.tool()
def tela_generate_video(
    prompt: str,
    video_submode: str = "standard",
    size: str = "1280x704",
    seconds: int = 5,
    ref_items: Optional[List[str]] = None,
    first_frame: str = "",
    last_frame: str = "",
    audio_mode: str = "generate",
    checkpoint: str = "auto",
    steps: int = 0,
    seed: int = -1,
    extra_args: str = "",
    extend_video: str = "",
    wait_seconds: int = WAIT_DEFAULT,
) -> Dict[str, Any]:
    """生成视频并等待完成。video_submode 可选 standard/multiref/fl2va/extend（extend = 接着 extend_video 结尾续写，seconds 为新增时长，需 tela ≥ 0.5.21）；ref_items 为图片/视频/音频绝对路径列表，按顺序对应 <Picture N>/<Video N>/<Audio N>。"""
    payload = {
        "prompt": prompt,
        "video_submode": video_submode,
        "size": size,
        "seconds": seconds,
        "ref_items": ref_items or [],
        "first_frame": first_frame,
        "last_frame": last_frame,
        "audio_mode": audio_mode,
        "checkpoint": checkpoint,
        "steps": steps,
        "seed": seed,
        "extra_args": extra_args,
    }
    if extend_video:
        payload["extend_video"] = extend_video
    return _start(payload, "/api/generate/video", wait_seconds)


@mcp.tool()
def tela_swap_video(
    role_image: str,
    guide_video: str,
    role_desc: str,
    target_desc: str = "",
    extra_ref_images: Optional[List[str]] = None,
    char_type: str = "realistic",
    duration_mode: str = "preview_5s",
    keep_bg: bool = True,
    size: str = "auto",
    steps: int = 0,
    swap_engine: str = "ref2va",
    wait_seconds: int = WAIT_DEFAULT,
) -> Dict[str, Any]:
    """视频换人并等待完成。role_image 是角色参考图绝对路径，guide_video 是原视频绝对路径，role_desc 描述要换成的角色，target_desc 描述要替换掉谁。char_type 可选 realistic/cartoon_3d/anime。swap_engine 可选 ref2va（默认）/ viggle（Viggle Remake，原视频不用打码）。"""
    payload = {
        "role_image": role_image,
        "guide_video": guide_video,
        "role_desc": role_desc,
        "target_desc": target_desc,
        "extra_ref_images": extra_ref_images or [],
        "char_type": char_type,
        "duration_mode": duration_mode,
        "keep_bg": keep_bg,
        "size": size,
        "steps": steps,
        "swap_engine": swap_engine,
    }
    return _start(payload, "/api/generate/swap", wait_seconds)


@mcp.tool()
def tela_workflows() -> Dict[str, Any]:
    """列出所有命名工作流预设（固化了主模型/LoRA组合/引擎参数）。调用 tela_workflow_run 前可先看可用名字。"""
    data = _get("/api/workflows")
    wfs = data.get("workflows") or {}
    out = []
    for name, wf in wfs.items():
        out.append({
            "name": name, "label": wf.get("label") or name,
            "kind": wf.get("kind") or "video",
            "checkpoint": wf.get("checkpoint") or "auto",
            "loras": wf.get("loras") or [], "defaults": wf.get("defaults") or {},
            "engine": wf.get("engine") or {},
        })
    return {"count": len(out), "workflows": out}


@mcp.tool()
def tela_workflow_save(name: str, config: Dict[str, Any]) -> Dict[str, Any]:
    """新增或修改一个命名工作流预设。config 含 kind/checkpoint/loras[{path,weight,mode}]/defaults/engine。保存后前端和 MCP 立即可用。"""
    return _post("/api/workflows/save", {"name": name, "config": config})


@mcp.tool()
def tela_workflow_run(
    name: str,
    prompt: str,
    refs: Optional[List[str]] = None,
    overrides: Optional[Dict[str, Any]] = None,
    wait_seconds: int = WAIT_DEFAULT,
) -> Dict[str, Any]:
    """按工作流名生成并等待完成：只传名字+提示词+素材，自动展开预设的模型/LoRA/引擎参数。overrides 可单次覆盖任意字段。"""
    if _get("/api/task").get("running"):
        return {"ok": False, "error": "中台已有任务在运行"}
    base: Dict[str, Any] = {"prompt": prompt}
    if refs:
        base["ref_items"] = refs
    if overrides:
        base["overrides"] = overrides
    resolved = _post("/api/workflows/resolve", {"name": name, "base": base})
    endpoint = resolved.get("endpoint") or "/api/generate/video"
    payload = resolved.get("payload") or {}
    _post(endpoint, payload)
    return _wait_task(wait_seconds)


@mcp.tool()
def tela_workflow_batch(
    jobs: List[Dict[str, Any]],
    on_error: str = "continue",
    wait_seconds: int = WAIT_DEFAULT,
) -> Dict[str, Any]:
    """批量串行执行多个工作流（中台同一时刻只能跑一个）。每个 job 含 workflow/prompt/refs/overrides。返回每个结果。"""
    results = []
    for i, job in enumerate(jobs):
        name = job.get("workflow") or job.get("name")
        prompt = job.get("prompt")
        if not name or not prompt:
            results.append({"index": i, "ok": False, "error": "缺少 workflow 或 prompt"})
            continue
        base: Dict[str, Any] = {"prompt": prompt}
        if job.get("refs"):
            base["ref_items"] = job["refs"]
        if job.get("overrides"):
            base["overrides"] = job["overrides"]
        try:
            resolved = _post("/api/workflows/resolve", {"name": name, "base": base})
            _post(resolved.get("endpoint") or "/api/generate/video", resolved.get("payload") or {})
            r = _wait_task(wait_seconds)
            results.append({"index": i, "workflow": name, "ok": r.get("ok"),
                            "result": r.get("result"), "error": r.get("error") or ""})
        except Exception as e:
            results.append({"index": i, "workflow": name, "ok": False, "error": str(e)})
        if not results[-1].get("ok") and on_error == "stop":
            break
    return {"total": len(jobs), "done": len(results),
            "ok_count": sum(1 for r in results if r.get("ok")), "results": results}


if __name__ == "__main__":
    mcp.run()
