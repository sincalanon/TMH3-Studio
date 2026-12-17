# -*- coding: utf-8 -*-
"""llm.service — split from legacy studio/app.py."""
from __future__ import annotations

import base64
import json
import mimetypes
import os
from pathlib import Path
import re
import subprocess
import time
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException
import requests
from tmh3_studio.core.paths import OUTPUT_DIR
from tmh3_studio.core.system import find_tool
from tmh3_studio.library.media import probe_media_file

def llm_is_local(base_url: str) -> bool:
    try:
        host = (urlparse(base_url.strip()).hostname or "").lower()
    except Exception:
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith(".local")


def llm_configured(cfg: dict[str, Any]) -> bool:
    base = (cfg.get("llm_api_base") or "").strip()
    key = (cfg.get("llm_api_key") or "").strip()
    return bool(base) and (bool(key) or llm_is_local(base))


def llm_chat_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url.endswith("/chat/completions"):
        url = url + "/chat/completions"
    return url


def llm_models_url(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    if not url.endswith("/models"):
        url = url + "/models"
    return url


def llm_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    k = api_key.strip()
    if k:
        headers["Authorization"] = f"Bearer {k}"
    return headers


def extract_llm_content(data: dict[str, Any]) -> str:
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


def parse_llm_json(raw: str) -> dict[str, Any]:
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


def ensure_upload_path(raw_path: str) -> Path:
    p = Path(raw_path.strip()).resolve()
    uploads_root = (OUTPUT_DIR / "uploads").resolve()
    try:
        p.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="仅支持分析当前工作台已上传的素材文件") from exc
    if not p.is_file():
        raise HTTPException(status_code=404, detail="找不到已上传的素材文件，请重新上传")
    return p


def image_to_data_uri(img_path: Path, max_side: int = 1024) -> str:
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


def video_frames_to_data_uri(video_path: Path) -> str:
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


def vision_error(resp: requests.Response, model_name: str) -> HTTPException:
    snippet = resp.text[:200].strip()
    if resp.status_code in (400, 404, 422):
        # The request is otherwise trivial, so a client error here almost always means the model cannot take images
        return HTTPException(
            status_code=400,
            detail=f"当前模型「{model_name}」不支持看图或名称有误。{_VISION_MODEL_HINT}（服务商返回 {resp.status_code}：{snippet}）",
        )
    return HTTPException(status_code=502, detail=f"视觉模型返回错误 ({resp.status_code})：{snippet}")


def clean_model_output(text: str) -> str:
    """Drops reasoning blocks and code fences some models wrap around their answer."""
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I).strip()
    t = re.sub(r"^```[a-zA-Z]*\s*", "", t)
    t = re.sub(r"\s*```\s*$", "", t)
    return t.strip()


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_clean_model_output = clean_model_output
_ensure_upload_path = ensure_upload_path
_extract_llm_content = extract_llm_content
_image_to_data_uri = image_to_data_uri
_llm_chat_url = llm_chat_url
_llm_configured = llm_configured
_llm_headers = llm_headers
_llm_is_local = llm_is_local
_llm_models_url = llm_models_url
_parse_llm_json = parse_llm_json
_video_frames_to_data_uri = video_frames_to_data_uri
_vision_error = vision_error
