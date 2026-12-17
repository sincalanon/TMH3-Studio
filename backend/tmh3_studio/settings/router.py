# -*- coding: utf-8 -*-
"""settings.router — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import json
from typing import Any

from tmh3_studio.core.config import machine_fingerprint, load_config, save_config
from tmh3_studio.core.paths import UI_STATE_FILE, USERDATA_DIR
from tmh3_studio.core.system import set_persistent_env_models
from tmh3_studio.engine.model_registry import flatten_subfolders_with_hardlinks
from tmh3_studio.settings.schemas import SettingsReq, UiStateReq
from tmh3_studio.setup.service import resolve_comfy_models_dir
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/ui-state")
def api_get_ui_state() -> dict[str, Any]:
    """读取本机 UI 缓存。只有机器指纹匹配才返回，避免换机后泄露原机参数。"""
    try:
        if not UI_STATE_FILE.is_file():
            return {}
        payload = json.loads(UI_STATE_FILE.read_text(encoding="utf-8"))
        if payload.get("machine") != machine_fingerprint():
            return {}
        return {"state": payload.get("state", {})}
    except Exception:
        return {}


@router.post("/api/ui-state")
def api_save_ui_state(req: UiStateReq) -> dict[str, Any]:
    """写入本机 UI 缓存。写到包体外的 .tela-studio-userdata，随本机保留、不随包体分发。"""
    try:
        USERDATA_DIR.mkdir(parents=True, exist_ok=True)
        payload = {
            "machine": machine_fingerprint(),
            "saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "state": req.state,
        }
        tmp = UI_STATE_FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(UI_STATE_FILE)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@router.post("/api/settings")
def api_save_settings(req: SettingsReq) -> dict[str, Any]:
    cfg = load_config()
    if req.models_dir is not None and req.models_dir.strip():
        mdir = resolve_comfy_models_dir(req.models_dir)
        for sub in ("diffusion_models", "text_encoders", "vae", "loras"):
            (mdir / sub).mkdir(parents=True, exist_ok=True)
        flatten_subfolders_with_hardlinks(mdir)
        set_persistent_env_models(str(mdir))
        cfg["models_dir"] = str(mdir)
    if req.vram_policy is not None:
        cfg["vram_policy"] = req.vram_policy
    if req.ram_budget is not None:
        cfg["ram_budget"] = req.ram_budget
    if req.spill_dir is not None:
        cfg["spill_dir"] = req.spill_dir.strip().strip('"')
    if req.text_encoder_mode is not None:
        cfg["text_encoder_mode"] = req.text_encoder_mode
    if req.mcp_with_app is not None:
        cfg["mcp_with_app"] = bool(req.mcp_with_app)
    if req.onboarding_done is not None:
        cfg["onboarding_done"] = bool(req.onboarding_done)
    if req.llm_api_base is not None:
        cfg["llm_api_base"] = req.llm_api_base.strip()
    if req.llm_api_key is not None:
        cfg["llm_api_key"] = req.llm_api_key.strip()
    if req.llm_model is not None:
        cfg["llm_model"] = req.llm_model.strip()
    if req.llm_auto_analyze is not None:
        cfg["llm_auto_analyze"] = bool(req.llm_auto_analyze)
    save_config(cfg)
    return {"ok": True, "config": cfg}
