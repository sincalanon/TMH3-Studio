# -*- coding: utf-8 -*-
"""设置 → MCP：随应用启动开关、日志查看接口、开机自启在非 Windows 的降级。"""
from __future__ import annotations

import os

import pytest

from tmh3_studio.mcp import service

H = {"X-Tela-Source": "local"}


def test_log_endpoint_missing_file(client, monkeypatch, tmp_path):
    monkeypatch.setattr(service, "MCP_BRIDGE_LOG", tmp_path / "bridge.log")
    r = client.get("/api/mcp/log", headers=H)
    assert r.status_code == 200
    d = r.json()
    assert d["exists"] is False and d["text"] == "" and d["lines"] == 200


def test_log_endpoint_tail_and_errors(client, monkeypatch, tmp_path):
    log = tmp_path / "bridge.log"
    lines = [f"[2026-12-17 10:00:{i % 60:02d}] tools/call tela_status ok #{i}" for i in range(300)]
    lines += ["[2026-12-17 10:05:00] ERROR 连接后端失败", "Traceback (most recent call last):"]
    log.write_text("\n".join(lines), encoding="utf-8")
    monkeypatch.setattr(service, "MCP_BRIDGE_LOG", log)
    d = client.get("/api/mcp/log", params={"lines": 50}, headers=H).json()
    out = d["text"].splitlines()
    assert len(out) == 50 and out[-1].startswith("Traceback")
    assert d["errors"] == 2 and d["size"] > 0 and d["modified"]
    # 上限 1000；0 / 缺省按 200
    assert client.get("/api/mcp/log", params={"lines": 99999}, headers=H).json()["lines"] == 1000
    assert client.get("/api/mcp/log", params={"lines": 0}, headers=H).json()["lines"] == 200


def test_log_reads_only_tail_of_big_file(monkeypatch, tmp_path):
    log = tmp_path / "bridge.log"
    log.write_text(("x" * 100 + "\n") * 20000 + "LAST LINE", encoding="utf-8")  # 约 2 MB
    monkeypatch.setattr(service, "MCP_BRIDGE_LOG", log)
    d = service.mcp_log_read(10)
    assert d["text"].splitlines()[-1] == "LAST LINE"


def test_status_has_with_app_and_settings_roundtrip(client):
    assert client.get("/api/mcp/status", headers=H).json()["with_app"] is False  # 测试环境变量强制关
    r = client.post("/api/settings", json={"mcp_with_app": False}, headers=H)
    assert r.json()["config"]["mcp_with_app"] is False
    r = client.post("/api/settings", json={"mcp_with_app": True}, headers=H)
    assert r.json()["config"]["mcp_with_app"] is True
    assert client.get("/api/status", headers=H).json()["config"]["mcp_with_app"] is True


@pytest.mark.skipif(os.name == "nt", reason="非 Windows 的降级行为")
def test_autostart_unsupported_off_windows(client):
    d = client.get("/api/mcp/autostart", headers=H).json()
    assert d["supported"] is False and d["enabled"] is False
    r = client.post("/api/mcp/autostart", json={"enabled": True}, headers=H)
    assert r.status_code == 400 and "Windows" in r.json()["detail"]


def test_autospawn_rules(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr(service, "mcp_spawn_bridge", lambda cwd: spawned.append(cwd))
    monkeypatch.delenv("TMH3_MCP_AUTOSPAWN", raising=False)
    # 开关关闭
    assert service.mcp_autospawn({"mcp_with_app": False}, tmp_path) == "disabled"
    # 端口已有人监听（bat / 开机自启已拉起）
    monkeypatch.setattr(service, "mcp_port_listening", lambda timeout=0.5: True)
    assert service.mcp_autospawn({}, tmp_path) == "already_running"
    # 默认开启 + 端口空闲 → 拉起
    monkeypatch.setattr(service, "mcp_port_listening", lambda timeout=0.5: False)
    assert service.mcp_autospawn({}, tmp_path) == "spawned" and spawned == [tmp_path]
    # 环境变量强制关闭
    monkeypatch.setenv("TMH3_MCP_AUTOSPAWN", "0")
    assert service.mcp_autospawn({"mcp_with_app": True}, tmp_path) == "disabled"
    # 脚本缺失
    monkeypatch.delenv("TMH3_MCP_AUTOSPAWN")
    monkeypatch.setattr(service, "MCP_BRIDGE_SCRIPT", tmp_path / "nope.py")
    assert service.mcp_autospawn({}, tmp_path) == "missing"


def test_autostart_ps1_points_at_sibling_bridge():
    text = service.MCP_AUTOSTART_SCRIPT.read_text(encoding="utf-8")
    assert "Join-Path $PSScriptRoot 'bridge.py'" in text
    # 旧写法会拼成 backend\tmh3_studio\backend\tmh3_studio\mcp\bridge.py，开机自启永远不生效
    assert "'backend\\tmh3_studio\\mcp\\bridge.py'" not in text


def test_local_calls_ignore_system_proxy():
    # 开着全局代理时，本机 127.0.0.1 的探测不能走代理
    assert service.local_http().trust_env is False
    from tmh3_studio.mcp import bridge

    assert not any(isinstance(h, __import__("urllib.request").request.ProxyHandler) and h.proxies
                   for h in bridge._LOCAL_OPENER.handlers)


def test_bridge_args_follow_backend_port(monkeypatch):
    monkeypatch.delenv("TMH3_STUDIO_ACTIVE_PORT", raising=False)
    assert "--backend" not in service.mcp_bridge_args()
    monkeypatch.setenv("TMH3_STUDIO_ACTIVE_PORT", "17860")
    assert "--backend" not in service.mcp_bridge_args()
    monkeypatch.setenv("TMH3_STUDIO_ACTIVE_PORT", "17862")
    a = service.mcp_bridge_args()
    assert a[-2:] == ["--backend", "http://127.0.0.1:17862"] and "--port" in a


def test_workflow_save_validates_new_names(client):
    ok = client.post("/api/workflows/save", headers=H,
                     json={"name": "pika-2step", "config": {"label": "Pika 两步", "kind": "video",
                                                            "defaults": {"video_submode": "multiref"}}})
    assert ok.status_code == 200 and ok.json()["ok"]
    bad = client.post("/api/workflows/save", headers=H, json={"name": "中文名", "config": {"kind": "image"}})
    assert bad.status_code == 400 and "MCP" in bad.json()["detail"]
    bad = client.post("/api/workflows/save", headers=H, json={"name": "x1", "config": {"kind": "audio"}})
    assert bad.status_code == 400
    # 已存在的旧名字（比如历史数据里的中文名）照旧能覆盖保存
    from tmh3_studio.core.config import load_workflows, save_workflows

    data = load_workflows()
    data["workflows"]["旧方案"] = {"label": "旧方案", "kind": "image"}
    save_workflows(data)
    again = client.post("/api/workflows/save", headers=H, json={"name": "旧方案", "config": {"label": "旧方案", "kind": "image"}})
    assert again.status_code == 200
    client.post("/api/workflows/delete", headers=H, json={"name": "旧方案"})
    client.post("/api/workflows/delete", headers=H, json={"name": "pika-2step"})
