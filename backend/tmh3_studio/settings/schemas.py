# -*- coding: utf-8 -*-
"""设置与 UI 状态的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from tmh3_studio.core.choices import RamBudget, TextEncoderMode, VramPolicy


class SettingsReq(BaseModel):
    models_dir: str | None = None
    vram_policy: VramPolicy | None = None
    ram_budget: RamBudget | None = None  # 内存上限（--ram-budget）
    spill_dir: str | None = None  # 溢出目录（--spill-dir），空串 = tela 默认
    text_encoder_mode: TextEncoderMode | None = None  # auto | plato_2b
    onboarding_done: bool | None = None  # 首次配置向导完成 / 跳过
    llm_api_base: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_auto_analyze: bool | None = None
    mcp_with_app: bool | None = None  # MCP 桥接随 TMH3 Studio 一起启动


class UiStateReq(BaseModel):
    machine: str = ""
    state: dict[str, Any] = {}
