# -*- coding: utf-8 -*-
"""core.config — split from legacy studio/app.py."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Any

from tmh3_studio.core.paths import CONFIG_FILE, ROOT_DIR, WORKFLOWS_FILE

def load_workflows() -> dict[str, Any]:
    """读取命名工作流预设注册表（workflows.json）。文件不存在时返回空表。"""
    fallback: dict[str, Any] = {"version": 1, "workflows": {}}
    if not WORKFLOWS_FILE.is_file():
        return fallback
    try:
        data = json.loads(WORKFLOWS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("workflows"), dict):
            return data
    except Exception:
        pass
    return fallback


def save_workflows(data: dict[str, Any]) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("workflows"), dict):
        raise ValueError("workflows 结构无效")
    tmp = WORKFLOWS_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(WORKFLOWS_FILE)


def machine_fingerprint() -> str:
    """本机指纹：仅同一台机器 + 同一 Windows 用户才认可缓存，他人拿到文件也不会加载。"""
    seed = "|".join([
        os.environ.get("COMPUTERNAME", ""),
        os.environ.get("USERNAME", ""),
        str(ROOT_DIR),
    ])
    return hashlib.sha256(seed.encode("utf-8", "ignore")).hexdigest()[:24]


def load_config() -> dict[str, Any]:
    default_models = os.environ.get("TELA_MODELS") or os.environ.get("H3_MODELS") or ""
    cfg: dict[str, Any] = {
        "onboarding_done": False,
        "user_mode": "",
        "models_dir": default_models,
        "vram_policy": "auto",  # auto | quality | speed | low_vram
        "ram_budget": "auto",  # auto | 8gb | 12gb | 16gb | 24gb（--ram-budget）
        "spill_dir": "",  # --spill-dir，空 = tela 默认
        "text_encoder_mode": "auto",  # auto | plato_2b
        "llm_api_base": "",
        "llm_api_key": "",
        "llm_model": "deepseek-chat",
        "llm_auto_analyze": True,
        "mcp_with_app": True,  # 后端启动时顺带拉起 MCP 桥接（17861 已有人监听则跳过）
    }
    if CONFIG_FILE.is_file():
        try:
            saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                cfg.update(saved)
        except Exception:
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(CONFIG_FILE)


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_machine_fingerprint = machine_fingerprint
