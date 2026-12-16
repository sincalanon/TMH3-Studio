# -*- coding: utf-8 -*-
"""安装向导 / 模型下载 / 量化的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from pydantic import BaseModel

from tmh3_studio.core.choices import NewbieBundle


class ComfySetupReq(BaseModel):
    path: str


class NewbieSetupReq(BaseModel):
    path: str


class NewbieBootstrapReq(BaseModel):
    path: str
    bundle: NewbieBundle = "auto"  # auto | newbie_lite（newbie_ms 为旧值，按 newbie_lite 处理）


class DownloadReq(BaseModel):
    model_ids: list[str]


class QuantizeReq(BaseModel):
    src_checkpoint: str
    dst_filename: str = "minimax-h3-ref2va-local-int4.safetensors"
