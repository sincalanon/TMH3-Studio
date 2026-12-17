# -*- coding: utf-8 -*-
"""tasks.materials — split from legacy studio/app.py."""
from __future__ import annotations

from pathlib import Path


class BatchSkipped(RuntimeError):
    """批量任务被服务端规则拦截（如素材缺失/中文正文），记为失败并继续队列。"""


def missing_material_paths(paths: list[str]) -> list[str]:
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


def req_material_paths(req) -> list[str]:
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
    if getattr(req, "video_submode", "") == "extend" and getattr(req, "extend_video", ""):
        paths.append(req.extend_video)
    if getattr(req, "audio_mode", "") == "custom_file" and getattr(req, "audio_file", ""):
        paths.append(req.audio_file)
    return paths


def assert_materials_present(req, *, batch: bool = False) -> None:
    """素材缺失时在占用显存之前拦截。batch=True 抛 BatchSkipped（记失败继续队列），否则抛 RuntimeError。"""
    missing = missing_material_paths(req_material_paths(req))
    if not missing:
        return
    detail = "素材缺失，无法生成：" + "；".join(missing) + "。请重新上传或在原路径放回该文件后再试。"
    raise BatchSkipped(detail) if batch else RuntimeError(detail)


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_assert_materials_present = assert_materials_present
_missing_material_paths = missing_material_paths
_req_material_paths = req_material_paths
