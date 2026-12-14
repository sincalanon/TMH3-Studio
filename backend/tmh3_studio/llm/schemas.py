# -*- coding: utf-8 -*-
"""LLM 写词 / 扩写 / 看图分析的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from pydantic import BaseModel

from tmh3_studio.core.choices import BlurMode, CharType, FrameRole, PolishMode, PromptStyle, WriteMode


class LlmTestReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""
    llm_model: str = ""


class LlmModelsReq(BaseModel):
    llm_api_base: str = ""
    llm_api_key: str = ""


class AnalyzeMediaReq(BaseModel):
    role_image: str = ""  # exactly one of role_image / guide_video is set
    guide_video: str = ""


class AiWritePromptReq(BaseModel):
    mode: WriteMode = "image"  # image | video_standard | video_multiref | video_fl2va
    images: list[str] = []  # uploaded reference images, in <Picture 1..N> order
    frame_role: FrameRole = ""  # video_fl2va with a single picture: "first" or "last"
    other_refs: list[str] = []  # tags of references the model cannot look at, e.g. ["<Video 1>", "<Audio 1>"]
    user_text: str = ""  # optional notes in any language; may be empty


class PolishPromptReq(BaseModel):
    mode: PolishMode  # image | video_base | video_multiref | video_fl2va | swap
    raw_text: str
    has_ref_image: bool = False
    blur_mode: BlurMode = "none"
    keep_bg: bool = True
    char_type: CharType = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: PromptStyle = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    extra_ref_count: int = 0
    target_desc: str = ""  # who in <Video 1> gets replaced (essential in multi-person shots)
