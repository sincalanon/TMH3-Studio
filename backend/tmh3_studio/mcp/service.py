# -*- coding: utf-8 -*-
"""mcp.service — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import os
import re
import socket
import subprocess
import sys
from typing import Any

from pathlib import Path

_MCP_DIR = Path(__file__).resolve().parent

MCP_BRIDGE_URL = "http://127.0.0.1:17861"
MCP_BRIDGE_SCRIPT = _MCP_DIR / "bridge.py"
MCP_BRIDGE_LOG = _MCP_DIR / "bridge.log"
MCP_AUTOSTART_SCRIPT = _MCP_DIR / "mcp-autostart.ps1"
MCP_RUN_NAME = "TelaMcpBridge"          # HKCU Run 项名（开机自启）
MCP_PORT = 17861
MCP_LOG_MAX_LINES = 1000                # 日志查看一次最多读多少行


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


def mcp_log_read(lines: int = 200) -> dict[str, Any]:
    """日志查看器用：读末尾 N 行（1~1000），附带文件大小与修改时间。"""
    lines = max(1, min(int(lines or 200), MCP_LOG_MAX_LINES))
    info: dict[str, Any] = {"path": str(MCP_BRIDGE_LOG), "exists": MCP_BRIDGE_LOG.exists(), "lines": lines,
                            "text": "", "size": 0, "modified": "", "errors": 0}
    if not info["exists"]:
        return info
    try:
        st = MCP_BRIDGE_LOG.stat()
        info["size"] = st.st_size
        info["modified"] = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        # 大文件只读末尾 512 KB，避免一次读入几十 MB
        with MCP_BRIDGE_LOG.open("rb") as f:
            if st.st_size > 512 * 1024:
                f.seek(st.st_size - 512 * 1024)
            raw = f.read().decode("utf-8", errors="replace")
        tail = raw.splitlines()[-lines:]
        info["text"] = "\n".join(tail)
        info["errors"] = sum(1 for ln in tail if re.search(r"error|exception|traceback|失败|错误", ln, re.I))
    except Exception as exc:
        info["text"] = f"读取日志失败：{exc}"
    return info


def local_http():
    """访问本机桥接用的 requests 会话：不读系统代理（trust_env=False），
    否则开着全局代理时 127.0.0.1 也会被转给代理，状态误报「已断开」。"""
    import requests

    sess = requests.Session()
    sess.trust_env = False
    return sess


def mcp_port_listening(timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", MCP_PORT), timeout=timeout):
            return True
    except OSError:
        return False


def mcp_python_exe() -> Path:
    """优先 pythonw.exe（Windows 下不弹黑框），没有就用当前解释器。"""
    exe = Path(sys.executable).with_name("pythonw.exe")
    return exe if exe.is_file() else Path(sys.executable)


def mcp_bridge_args() -> list[str]:
    """桥接命令行。后端不在默认 17860 时（自动找的空闲端口 / TMH3_STUDIO_PORT）带上 --backend。"""
    args = [str(mcp_python_exe()), str(MCP_BRIDGE_SCRIPT), "--port", str(MCP_PORT)]
    port = os.environ.get("TMH3_STUDIO_ACTIVE_PORT", "").strip()
    if port.isdigit() and port != "17860":
        args += ["--backend", f"http://127.0.0.1:{port}"]
    return args


def mcp_spawn_bridge(cwd: Path) -> subprocess.Popen:
    """拉起桥接进程（不等待就绪）。日志由 bridge.py 自己写到 bridge.log。"""
    return subprocess.Popen(
        mcp_bridge_args(),
        cwd=str(cwd),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def mcp_with_app_enabled(cfg: dict[str, Any]) -> bool:
    """「随 TMH3 Studio 一起启动」开关；环境变量 TMH3_MCP_AUTOSPAWN=0 强制关闭（测试 / 调试用）。"""
    if os.environ.get("TMH3_MCP_AUTOSPAWN", "").strip() == "0":
        return False
    return bool(cfg.get("mcp_with_app", True))


def mcp_autospawn(cfg: dict[str, Any], cwd: Path) -> str:
    """后端启动时调用：开关打开且 17861 没人监听才拉起，避免和 bat / 开机自启重复。返回结果说明。"""
    if not mcp_with_app_enabled(cfg):
        return "disabled"
    if not MCP_BRIDGE_SCRIPT.is_file():
        return "missing"
    if mcp_port_listening():
        return "already_running"
    try:
        mcp_spawn_bridge(cwd)
        return "spawned"
    except Exception as exc:
        return f"error: {exc}"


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
    return {"enabled": enabled, "command": command, "script": str(MCP_AUTOSTART_SCRIPT), "supported": os.name == "nt"}


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_mcp_autostart_read = mcp_autostart_read
_mcp_bridge_pid = mcp_bridge_pid
_mcp_last_activity = mcp_last_activity
_mcp_log_tail = mcp_log_tail
