# -*- coding: utf-8 -*-
"""工作流预设的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class WorkflowSaveReq(BaseModel):
    name: str
    config: dict[str, Any]


class WorkflowDeleteReq(BaseModel):
    name: str


class WorkflowResolveReq(BaseModel):
    name: str
    base: dict[str, Any] = {}  # 请求级覆盖：prompt / refs / overrides
