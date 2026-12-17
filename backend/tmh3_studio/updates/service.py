# -*- coding: utf-8 -*-
"""updates.service — split from legacy studio/app.py."""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any

import requests
from tmh3_studio.engine.version import RECOMMENDED_TELA, detect_tela_version

# ==================== 版本检查更新 ====================
# 两类版本：客户端（本项目，含 Electron 壳）与 Tela 主程序（上游引擎）
CLIENT_VERSION = "2.0.0-alpha.2"                                # 当前客户端版本
UPDATE_REPO = "sincalanon/TMH3-Studio"                   # 客户端更新仓库
LOCAL_VERSION = CLIENT_VERSION                          # 兼容旧调用
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
# 上游 Tela 主程序
TELA_REPO = "sfumato-ai/tela"
TELA_API = f"https://api.github.com/repos/{TELA_REPO}/releases/latest"
_TELA_VERSION_CACHE = ""                                # 主程序版本启动时探测一次后缓存
_UPDATE_CACHE: dict[str, Any] = {"ts": 0.0, "data": None}
_UPDATE_TTL = 30.0                                      # 30 秒内不重复请求


def _ver_tuple(v: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:3]) if nums else (0,)


def github_token() -> str:
    """读取本机 GitHub CLI 凭证（仅服务端使用，绝不返回前端），用于绕开匿名 API 限流。"""
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok.strip()
    try:
        candidates = [
            Path.home() / "AppData" / "Roaming" / "GitHub CLI" / "hosts.yml",
            Path.home() / ".config" / "gh" / "hosts.yml",
        ]
        for hosts in candidates:
            if hosts.is_file():
                txt = hosts.read_text(encoding="utf-8", errors="replace")
                m = re.search(r"oauth_token:\s*(\S+)", txt)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    return ""


def detect_tela_version_text() -> str:
    """本机 Tela 主程序版本（委托 engine.version：优先 tela --version，再读 bin/tela.version）。"""
    return detect_tela_version().version


def spark_supported() -> bool:
    """`--spark` 在 tela 0.4.37 / 0.5.1 / 0.5.8 中都仍然存在（plan/make.cpp 的 "spark" 选项）。

    旧版代码认为「0.5.0 起移除了 --spark」并在 0.5.x 上关闭稀疏注意力加速，经源码核实这是误判，
    已改为始终可用。保留函数是为了兼容旧调用点。
    """
    return True


def check_one_release(api_url: str, repo: str, local_ver: str,
                       headers: dict[str, str]) -> dict[str, Any]:
    """检查单个仓库：返回状态、最新版本、发布页与更新提示。"""
    item: dict[str, Any] = {
        "current": local_ver, "latest": "", "status": "network_error",
        "message": "", "release_url": f"https://github.com/{repo}/releases", "repo": repo,
    }
    try:
        resp = requests.get(api_url, timeout=6, headers=headers)
        if resp.status_code == 200:
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            item["latest"] = tag.lstrip("v") if tag else ""
            item["release_url"] = data.get("html_url") or item["release_url"]
            if tag and local_ver and _ver_tuple(tag) > _ver_tuple(local_ver):
                item["status"] = "update"
                item["message"] = f"发现新版本 {tag}"
            else:
                item["status"] = "latest"
                item["message"] = "当前已是最新版本"
        elif resp.status_code == 404:
            item["status"] = "latest"
            item["message"] = "仓库暂无发布，当前已是最新"
        else:
            item["message"] = "网络连接失败，暂时无法检查更新"
    except Exception:
        item["message"] = "网络连接失败，暂时无法检查更新"
    return item





def annotate_tela_recommended(item: dict[str, Any]) -> dict[str, Any]:
    """在 tela 检查结果上标注推荐版本（RECOMMENDED_TELA）。

    推荐版本 ≠ 最新版本：latest 可能更新但未经 TMH3-Studio 验证；低于推荐版本时给出升级理由。
    """
    item["recommended"] = RECOMMENDED_TELA
    cur = item.get("current") or ""
    below = (not cur) or _ver_tuple(cur) < _ver_tuple(RECOMMENDED_TELA)
    item["below_recommended"] = below
    if below:
        why = "修复 32GB 内存电脑每次出片多等 20–30 秒加载、中文 Windows 1113 报错，并支持 RelayVSR 4× 超分"
        item["message"] = f"建议升级到推荐版本 v{RECOMMENDED_TELA}（{why}）" + (
            f"；最新为 v{item['latest']}" if item.get("latest") and item["latest"] != RECOMMENDED_TELA else "")
        if item.get("status") == "latest":
            item["status"] = "update"
    return item


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_annotate_tela_recommended = annotate_tela_recommended
_check_one_release = check_one_release
_detect_tela_version = detect_tela_version_text
_github_token = github_token
_spark_supported = spark_supported
