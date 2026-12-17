# -*- coding: utf-8 -*-
"""mcp.service — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import re
import subprocess
from typing import Any

from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent

MCP_BRIDGE_URL = "http://127.0.0.1:17861"
MCP_BRIDGE_SCRIPT = _MCP_DIR / "bridge.py"
MCP_BRIDGE_LOG = _MCP_DIR / "bridge.log"
MCP_AUTOSTART_SCRIPT = _MCP_DIR / "mcp-autostart.ps1"
MCP_RUN_NAME = "TelaMcpBridge"          # HKCU Run 项名（开机自启）


def mcp_log_tail(max_lines: int = 40, max_chars: int = 4000) -> str:
    """读取桥接日志末尾，供界面滚动查看错误。"""
    try:
        if not MCP_BRIDGE_LOG.exists():
            return ""
        text = MCP_BRIDGE_LOG.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        tail = "\n".join(lines[-max_lines:])
        return tail[-max_chars:]
    except Exception:
        return ""


def mcp_bridge_pid() -> int | None:
    """查 17861 监听进程 PID（Windows netstat）。"""
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and ":17861" in parts[1] and parts[3].upper() == "LISTENING":
                try:
                    return int(parts[-1])
                except ValueError:
                    return None
    except Exception:
        pass
    return None


def mcp_last_activity(active_window: int = 2) -> dict[str, Any]:
    """本次桥接启动后最近一次工具调用，并判断当前是否处于活跃调用期。

    从日志末尾向前扫描，遇到"Tela MCP 桥接启动"即停止，确保只统计本次启动之后
    的调用（重启后不会沿用上次的调用记录）。active 表示 active_window 秒内有调用，
    供状态区分"连接中"（有调用）与"空闲中"（桥接在线但无调用）。
    """
    result: dict[str, Any] = {"text": "", "age": None, "active": False}
    log_path = _MCP_DIR / "bridge.log"
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
        for line in reversed(text.splitlines()):
            if "Tela MCP 桥接启动" in line:
                break
            if "tools/call" not in line:
                continue
            m = re.match(r"\[([^\]]+)\]", line)
            ts = m.group(1) if m else ""
            result["text"] = ts or line[:40]
            if ts:
                try:
                    dt = datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                    age = (datetime.datetime.now() - dt).total_seconds()
                    if 0 <= age < 86400:
                        result["age"] = age
                        result["active"] = age <= active_window
                except Exception:
                    pass
            break
    except Exception:
        pass
    return result


# ---------- MCP 开机自启（HKCU Run 项，带端口检测的 ps1，避免与计划任务重复启动） ----------
def mcp_autostart_read() -> dict[str, Any]:
    """读取开机自启状态。任何异常都安全降级为未启用。"""
    enabled = False
    command = ""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_READ)
        try:
            command, _ = winreg.QueryValueEx(key, MCP_RUN_NAME)
            enabled = bool(command)
        finally:
            winreg.CloseKey(key)
    except FileNotFoundError:
        pass
    except Exception:
        pass
    return {"enabled": enabled, "command": command, "script": str(MCP_AUTOSTART_SCRIPT)}


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_mcp_autostart_read = mcp_autostart_read
_mcp_bridge_pid = mcp_bridge_pid
_mcp_last_activity = mcp_last_activity
_mcp_log_tail = mcp_log_tail
