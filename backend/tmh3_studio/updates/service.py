# -*- coding: utf-8 -*-
"""updates.service — split from legacy studio/app.py."""
from __future__ import annotations

import os
from pathlib import Path
import re
import subprocess
from typing import Any

import requests
from tmh3_studio.core.paths import ROOT_DIR, TELA_EXE

# ==================== 版本检查更新 ====================
# 两类版本：客户端（本项目，含 Electron 壳）与 Tela 主程序（上游引擎）
CLIENT_VERSION = "2.0.0-alpha.1"                                # 当前客户端版本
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


def _github_token() -> str:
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


def _detect_tela_version() -> str:
    """本机 Tela 主程序版本：优先读版本文件，缺失时尝试 tela.exe --version 探测。

    版本文件 bin/tela.version 随主程序分发；后台服务子进程输出不稳定，
    以文件为准最可靠。升级 tela.exe 时同步更新该文件即可。
    """
    global _TELA_VERSION_CACHE
    if _TELA_VERSION_CACHE:
        return _TELA_VERSION_CACHE
    version_file = ROOT_DIR / "bin" / "tela.version"
    try:
        if version_file.is_file():
            v = version_file.read_text(encoding="utf-8", errors="replace").strip()
            if v:
                _TELA_VERSION_CACHE = v.lstrip("v")
                return _TELA_VERSION_CACHE
    except Exception:
        pass
    # 兜底探测（可能失败，不影响主流程）
    try:
        if TELA_EXE.is_file():
            out = subprocess.run([str(TELA_EXE), "--version"], capture_output=True,
                                 text=True, timeout=8, encoding="utf-8", errors="replace")
            text = (out.stdout or "") + (out.stderr or "")
            m = re.search(r"tela\s+(\d+\.\d+(?:\.\d+)?)", text, re.I)
            if m:
                _TELA_VERSION_CACHE = m.group(1)
                return _TELA_VERSION_CACHE
    except Exception:
        pass
    return ""


def _spark_supported() -> bool:
    """tela v0.5.0 起移除了 --spark 参数（ABI v4 大重构），旧版保留原行为。

    版本探测为空时按旧版处理，避免误伤默认安装（当前自带 0.4.37）。
    """
    v = _detect_tela_version()
    if not v:
        return True
    return _ver_tuple(v) < (0, 5, 0)


def _check_one_release(api_url: str, repo: str, local_ver: str,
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


# 主程序版本在模块加载（主线程）时探测一次并落盘，避免请求线程里子进程输出不稳定
try:
    _TELA_VERSION_CACHE = _detect_tela_version() or ""
except Exception:
    _TELA_VERSION_CACHE = ""
