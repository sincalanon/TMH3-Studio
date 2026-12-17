# -*- coding: utf-8 -*-
"""updates.router — split from legacy studio/app.py."""
from __future__ import annotations

import time
from typing import Any

from tmh3_studio.updates.service import CLIENT_VERSION, TELA_API, TELA_REPO, UPDATE_API, UPDATE_REPO, _UPDATE_CACHE, _UPDATE_TTL, check_one_release, detect_tela_version_text, github_token
from tmh3_studio.engine.version import RECOMMENDED_TELA
from tmh3_studio.updates.service import annotate_tela_recommended
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/local-versions")
def api_local_versions():
    """仅返回本机版本号，不访问网络；版本更新页进入时即时展示。"""
    return {
        "client": CLIENT_VERSION,
        "tela": detect_tela_version_text() or "",
        "tela_recommended": RECOMMENDED_TELA,
    }


@router.get("/api/check-update")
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
    gh_tok = github_token()
    if gh_tok:
        headers["Authorization"] = f"Bearer {gh_tok}"

    client = check_one_release(UPDATE_API, UPDATE_REPO, CLIENT_VERSION, headers)
    tela = annotate_tela_recommended(check_one_release(TELA_API, TELA_REPO, detect_tela_version_text(), headers))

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
