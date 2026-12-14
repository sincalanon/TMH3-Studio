# -*- coding: utf-8 -*-
"""core.paths — split from legacy studio/app.py."""
from __future__ import annotations

import os
from pathlib import Path
import re


# 包目录：backend/tmh3_studio/
PACKAGE_DIR = Path(__file__).resolve().parent.parent
# 兼容旧代码里的 STUDIO_DIR（MCP 桥接脚本、桥接日志、autostart 脚本都放在包内）
STUDIO_DIR = PACKAGE_DIR


def _resolve_root_dir() -> Path:
    """Tela 根目录（含 bin/tela(.exe)、outputs/、workflows.json）。

    优先级：环境变量 TMH3_STUDIO_ROOT > 仓库根（backend/ 的上一级）。
    桌面壳（Tauri/Electron）启动后端时会显式传 TMH3_STUDIO_ROOT。
    """
    # 兼容 2.0 早期的旧变量名 TELA_STUDIO_ROOT
    env = (os.environ.get("TMH3_STUDIO_ROOT") or os.environ.get("TELA_STUDIO_ROOT") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return PACKAGE_DIR.parent.parent


ROOT_DIR = _resolve_root_dir()
# 新前端（React/Vite 构建产物）与旧单文件前端（过渡期保留在 /legacy）
FRONTEND_DIST_DIR = Path((os.environ.get("TMH3_FRONTEND_DIST") or os.environ.get("TELA_FRONTEND_DIST") or "") or (ROOT_DIR / "frontend" / "dist"))
LEGACY_STATIC_DIR = PACKAGE_DIR / "legacy_static"
BIN_DIR = ROOT_DIR / "bin"
TELA_EXE = BIN_DIR / ("tela.exe" if os.name == "nt" else "tela")
OUTPUT_DIR = ROOT_DIR / "outputs"
CONFIG_FILE = ROOT_DIR / "studio_config.json"
WORKFLOWS_FILE = ROOT_DIR / "workflows.json"

# 本机 UI 状态缓存：刻意放在包体目录之外（与 Tela-H3-Studio 同级），
# 这样打包/上传 GitHub 时不会把个人素材路径与提示词带出去；也不落在 C 盘。
# 路径跟随安装盘符（如 E:\App\Tela-H3-Studio -> E:\App\.tela-studio-userdata）。
USERDATA_DIR = ROOT_DIR.parent / ".tela-studio-userdata"
UI_STATE_FILE = USERDATA_DIR / "ui-state.json"


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\].*?(?:\x07|\x1b\\)")
HUD_UP_RE = re.compile(r"\x1b\[(\d+)A")
HUD_HIDE_CURSOR = "\x1b[?25l"
HUD_SHOW_CURSOR = "\x1b[?25h"
HUD_EL = "\x1b[K"


# ==============================================================================
# Global Task Runner & Live Log Broadcaster (Single GPU Serial Queue)
# ==============================================================================
DEBUG_LOG_FILE = OUTPUT_DIR / "latest_debug.log"


BATCH_DIR = OUTPUT_DIR / "batches"

# 轻量视频缩略图缓存：前端画廊用 <img> 代替几十个 <video preload="metadata">，
# 避免布局切换/滚动时浏览器同时解码多路视频造成卡顿。按需生成一次，之后直接命中文件。
THUMB_DIR = OUTPUT_DIR / ".thumbs"

OUTPUT_SUBDIRS = ("images", "videos", "swaps", "uploads", "cache")


def ensure_runtime_dirs() -> None:
    """创建运行期目录（bin/、outputs/ 各子目录、缩略图缓存）。

    以前写在模块顶层，任何 `import tmh3_studio.core.paths` 都会在磁盘上建目录（测试、MCP 桥接、
    脚本里只想读个常量也一样）。现在只在 `create_app()` 时调用一次；幂等，可重复调用。
    """
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    for sub in OUTPUT_SUBDIRS:
        (OUTPUT_DIR / sub).mkdir(parents=True, exist_ok=True)
    try:
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
