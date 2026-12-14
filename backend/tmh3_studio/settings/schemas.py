# -*- coding: utf-8 -*-
"""设置与 UI 状态的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from tmh3_studio.core.choices import VramPolicy


class SettingsReq(BaseModel):
    models_dir: str | None = None
    vram_policy: VramPolicy | None = None
    llm_api_base: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_auto_analyze: bool | None = None


class UiStateReq(BaseModel):
    machine: str = ""
    state: dict[str, Any] = {}
