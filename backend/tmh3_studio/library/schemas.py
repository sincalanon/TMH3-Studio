# -*- coding: utf-8 -*-
"""作品库的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from pydantic import BaseModel

from tmh3_studio.core.choices import MediaKind


class DeleteGalleryReq(BaseModel):
    kind: MediaKind  # swap | video | image
    name: str
