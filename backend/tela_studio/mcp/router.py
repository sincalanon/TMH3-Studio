# -*- coding: utf-8 -*-
"""mcp.router — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from typing import Any

from fastapi import HTTPException
import requests
from tela_studio.core.paths import ROOT_DIR
from tela_studio.mcp.service import MCP_AUTOSTART_SCRIPT, MCP_BRIDGE_LOG, MCP_BRIDGE_SCRIPT, MCP_BRIDGE_URL, MCP_RUN_NAME, _mcp_autostart_read, _mcp_bridge_pid, _mcp_last_activity, _mcp_log_tail
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/mcp/status")
def api_mcp_status() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    detail: dict[str, Any] = {}
    healthy = False
    try:
        r = requests.get(MCP_BRIDGE_URL + "/health", timeout=3)
        r.raise_for_status()
        detail = r.json()
        healthy = bool(detail.get("ok")) and bool(detail.get("tools"))
    except Exception as e:
        detail = {"error": str(e)}
    activity = _mcp_last_activity()
    # netstat 在中台进程内偶发失效（如刚杀完旧桥接），用 socket 探测端口兜底，避免误报 stopped
    if not pid:
        try:
            with socket.create_connection(("127.0.0.1", 17861), timeout=1):
                pid = -1  # 端口在线但拿不到 PID，用 -1 标记，避免误判为未启动
        except OSError:
            pass
    # 细分状态：无进程=未启动；进程在但不健康=已断开；健康且有近期调用=连接中；健康但无调用=空闲中
    if not pid:
        state = "stopped"
    elif not healthy:
        state = "disconnected"
    else:
        state = "connected" if activity.get("active") else "idle"
    return {
        "ok": healthy,
        "state": state,
        "url": MCP_BRIDGE_URL + "/mcp",
        "health_url": MCP_BRIDGE_URL + "/health",
        "pid": pid,
        "tools": len(detail.get("tools") or []),
        "last_activity": activity.get("text", ""),
        "active": bool(activity.get("active")),
        "error": detail.get("error", ""),
        "log_file": str(MCP_BRIDGE_LOG),
        "log_tail": _mcp_log_tail(),
        "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


@router.post("/api/mcp/open-log")
def api_mcp_open_log() -> dict[str, Any]:
    """在资源管理器中打开桥接日志所在文件夹并选中日志文件。"""
    path = MCP_BRIDGE_LOG
    opened = False
    if os.name == "nt":
        try:
            if path.exists():
                subprocess.Popen(["explorer", "/select,", str(path)])
            else:
                subprocess.Popen(["explorer", str(path.parent)])
            opened = True
        except Exception:
            opened = False
    return {"ok": opened, "path": str(path), "folder": str(path.parent)}


@router.post("/api/mcp/stop")
def api_mcp_stop() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    killed = False
    if pid:
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            killed = r.returncode == 0
        except Exception:
            pass
        time.sleep(0.8)
    result = api_mcp_status()
    result["stopped"] = bool(killed or not pid)
    result["previous_pid_killed"] = killed
    return result


@router.post("/api/mcp/restart")
def api_mcp_restart() -> dict[str, Any]:
    pid = _mcp_bridge_pid()
    killed = False
    if pid:
        try:
            r = subprocess.run(
                ["taskkill", "/PID", str(pid), "/F"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            killed = r.returncode == 0
        except Exception:
            pass
        time.sleep(1.2)
    if not MCP_BRIDGE_SCRIPT.is_file():
        raise HTTPException(status_code=500, detail="未找到桥接脚本 tela_mcp_bridge.py")
    # 优先用 pythonw.exe 拉起桥接，彻底避免控制台黑框；缺失时退回 sys.executable + CREATE_NO_WINDOW
    bridge_exe = Path(sys.executable).with_name("pythonw.exe")
    if not bridge_exe.is_file():
        bridge_exe = Path(sys.executable)
    subprocess.Popen(
        [str(bridge_exe), str(MCP_BRIDGE_SCRIPT), "--port", "17861"],
        cwd=str(ROOT_DIR),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    for _ in range(12):
        time.sleep(0.5)
        try:
            r = requests.get(MCP_BRIDGE_URL + "/health", timeout=2)
            if r.ok and r.json().get("ok"):
                result = api_mcp_status()
                result["restarted"] = True
                result["previous_pid_killed"] = killed
                return result
        except Exception:
            pass
    result = api_mcp_status()
    result["restarted"] = False
    result["previous_pid_killed"] = killed
    return result


@router.get("/api/mcp/autostart")
def api_mcp_autostart_get() -> dict[str, Any]:
    return _mcp_autostart_read()


@router.post("/api/mcp/autostart")
def api_mcp_autostart_set(req: dict[str, Any]) -> dict[str, Any]:
    enable = bool(req.get("enabled"))
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\CurrentVersion\Run",
                             0, winreg.KEY_SET_VALUE)
        try:
            if enable:
                if not MCP_AUTOSTART_SCRIPT.is_file():
                    raise HTTPException(status_code=500, detail="未找到开机自启脚本 mcp-autostart.ps1")
                py_exe = Path(sys.executable).with_name("pythonw.exe")
                if not py_exe.is_file():
                    py_exe = Path(sys.executable)
                ps_exe = Path(os.environ.get("WINDIR", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
                command = (f'"{ps_exe}" -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass '
                           f'-File "{MCP_AUTOSTART_SCRIPT}" -PyExe "{py_exe}"')
                winreg.SetValueEx(key, MCP_RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, MCP_RUN_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"设置开机自启失败：{exc}")
    return {**_mcp_autostart_read(), "ok": True}
