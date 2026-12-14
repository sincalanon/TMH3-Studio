# -*- coding: utf-8 -*-
"""library.router — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
from typing import Any
from urllib.parse import quote

from fastapi import File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from tmh3_studio.core.paths import OUTPUT_DIR, THUMB_DIR
from tmh3_studio.library.media import probe_media_file
from tmh3_studio.library.schemas import DeleteGalleryReq
from tmh3_studio.tasks.manager import TASKS
from fastapi import APIRouter
from tmh3_studio.responses import GalleryResponse, LibraryPage

router = APIRouter()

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


@router.get("/api/thumb")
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


def prewarm_gallery_thumbs() -> None:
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


# ==============================================================================
# File Upload, Gallery, Folder Opener & Prompt Polisher
# ==============================================================================
@router.post("/api/upload")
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


@router.get("/api/gallery", response_model=GalleryResponse, response_model_exclude_unset=True)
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


@router.get("/api/library", response_model=LibraryPage, response_model_exclude_unset=True)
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


@router.get("/api/work-info")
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


@router.post("/api/gallery/delete")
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


@router.post("/api/open-folder")
def api_open_folder() -> dict[str, Any]:
    if os.name == "nt":
        subprocess.Popen(["explorer", str(OUTPUT_DIR)])
    return {"ok": True, "path": str(OUTPUT_DIR)}
