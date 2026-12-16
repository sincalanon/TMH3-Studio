# -*- coding: utf-8 -*-
"""请求枚举字段的 Literal 类型（Phase 1b）。

`choice(...)` 生成 `Annotated[Literal[...], BeforeValidator]`：
- OpenAPI 里是带 enum 的字符串，前端生成的类型直接是联合字面量，写错值 tsc 就报错；
- 运行时先做宽松规整：去空白、转小写；空串 → 默认值（与旧代码 `x or "默认"` 的行为一致）；
- 规整后仍不在取值表里 → 422。以前这类值会被原样传给 tela 或悄悄回退成默认值，结果都不对。
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BeforeValidator


def choice(*values: str, empty_to: str | None = None, lower: bool = True) -> Any:
    def _norm(v: Any) -> Any:
        if v is None and empty_to is not None:
            return empty_to
        if isinstance(v, str):
            v = v.strip()
            if lower:
                v = v.lower()
            if v == "" and empty_to is not None:
                return empty_to
        return v

    return Annotated[Literal[values], BeforeValidator(_norm)]  # type: ignore[valid-type]


# 图片：与 engine.flags.IMAGE_SIZE_MAP 的键保持一致（tests 会核对）
IMAGE_ASPECTS = ("9:16", "2:3", "3:4", "1:1", "4:3", "3:2", "16:9", "21:9")
IMAGE_MEGAPIXELS = ("4mp", "8mp", "16mp")

Aspect = choice(*IMAGE_ASPECTS, empty_to="9:16")
Megapixels = choice(*IMAGE_MEGAPIXELS, empty_to="4mp")
VideoSubmode = choice("standard", "multiref", "fl2va", "extend", empty_to="standard")
VideoAudioMode = choice("generate", "forced", "custom_file", "none", empty_to="generate")
SwapAudioMode = choice("auto", "forced", "generate", "none", empty_to="auto")
SwapEngine = choice("ref2va", "viggle", empty_to="ref2va")
BlurMode = choice("none", "head_only", "full_body", empty_to="none")
CharType = choice("realistic", "cartoon_3d", "anime", empty_to="realistic")
PromptStyle = choice("concise", "h3_6section", empty_to="concise")
DurationMode = choice("preview_5s", "full", empty_to="preview_5s")
AccelMode = choice("auto", "anyflow2", empty_to="auto")  # = engine.accel.ACCEL_MODES
UpscaleMode = choice("off", "x2", "x4", empty_to="off")  # = engine.upscale.UPSCALE_MODES
LoraMode = choice("", "fold", "branch", "ref")
OnError = choice("continue", "stop", empty_to="continue")
MediaKind = choice("swap", "video", "image")
VramPolicy = choice("auto", "quality", "speed", "low_vram", empty_to="auto")
RamBudget = choice("auto", "8gb", "12gb", "16gb", "24gb", empty_to="auto")
TextEncoderMode = choice("auto", "plato_2b", empty_to="auto")
NewbieBundle = choice("auto", "newbie_ms", "newbie_lite", empty_to="auto")
WriteMode = choice("image", "video_standard", "video_multiref", "video_fl2va", empty_to="image")
PolishMode = choice("image", "video_base", "video_multiref", "video_fl2va", "swap")
FrameRole = choice("", "first", "last")
