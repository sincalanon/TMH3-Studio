# -*- coding: utf-8 -*-
"""生成请求（图片 / 视频 / 换人）与批量队列的请求模型（从 tmh3_studio/schemas.py 按模块拆出，旧导入路径仍可用）。"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from tmh3_studio.core.choices import (
    AccelMode,
    Aspect,
    BlurMode,
    CharType,
    DurationMode,
    LoraMode,
    Megapixels,
    OnError,
    PromptStyle,
    SwapAudioMode,
    SwapEngine,
    UpscaleMode,
    VideoAudioMode,
    VideoSubmode,
)


class LoraSpec(BaseModel):
    path: str
    weight: float = 1.0
    mode: LoraMode = ""  # "" | fold | branch | ref


class ImageGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名，非空时在 API 层展开为下列参数
    checkpoint: str = "auto"
    lora: str = "none"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    prompt: str
    aspect: Aspect = "9:16"  # 见 core.choices.IMAGE_ASPECTS
    megapixels: Megapixels = "4mp"  # 4mp | 8mp | 16mp
    ref_image: str = ""
    ref_images: list[str] = []  # Native H3 multi-image reference (<Picture 1> .. <Picture 9>)
    steps: int = 0  # 0 = auto (6 for H3-Image / Pika LoRA, 25 for Ref2VA/FL2VA base); >0 = exact user steps!
    seed: int = -1
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）：quant_*/sampler/cfg/shift/vram_budget/cuda_graph/steps
    extra_args: str = ""


class VideoGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名
    checkpoint: str = "auto"
    lora: str = "auto"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    prompt: str
    video_submode: VideoSubmode = "standard"  # standard | multiref | fl2va | extend（视频续写，tela ≥ 0.5.21）
    ref_image: str = ""
    ref_items: list[str] = []  # Mixed multi-modal refs: images (<Picture N>), videos (<Video N>), audio (<Audio N>)
    ref_items_mp: list[str] = []  # 与 ref_items 等长的可选分辨率（如 "0.23mp"），空串 = 自动；视频即 --ref clip.mp4:Xmp
    first_frame: str = ""
    last_frame: str = ""
    audio_file: str = ""  # Optional external soundtrack/voice file for --audio <path>
    size: str = "1280x704"
    seconds: int = 5
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: VideoAudioMode = "generate"  # generate | forced | custom_file | none
    seed: int = -1
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""
    accel: AccelMode = "auto"  # auto = 按 LoRA 自动 | anyflow2 = NVIDIA AnyFlow 2.0 四步加速（tela ≥ 0.5.6）
    # ---- 视频续写（video_submode=extend）：接着 extend_video 的结尾继续生成，seconds = 新增时长 ----
    extend_video: str = ""  # 原视频：本地绝对路径，或作品库里的 /outputs/videos|swaps|uploads/xxx.mp4
    extend_anchor_frames: int = 0  # 衔接段帧数（取原视频末尾），0 = 自动 39 帧（约 1.6 秒）
    extend_keep_audio: bool = True  # 衔接段同时锁定原视频的声音（原视频无音轨时自动关闭）
    extend_join: bool = True  # 生成后把「原视频 + 续写」拼成完整版（需 FFmpeg）
    upscale: UpscaleMode = "off"  # off | x2 | x4：生成后用 RelayVSR 超分（x2 需 tela ≥ 0.5.19，x4 需 ≥ 0.5.20）


class SwapGenReq(BaseModel):
    swap_engine: SwapEngine = "ref2va"  # ref2va = H3 Ref2VA 换人（默认，原有链路）| viggle = Viggle Remake（原视频不用打码）
    pin_frame: int = -1  # Viggle：角色图是从原视频第几帧改画的（>=0 时作为关键帧 --pins 锁定），-1 = 不锁
    viggle_mp: str = ""  # Viggle 输出精细度："" = 预设 0.38MP | "0.57" 更清晰更慢
    workflow: str = ""  # 工作流预设名
    checkpoint: str = "auto"
    lora: str = "auto"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    use_codecopsd: bool = False
    role_image: str
    extra_ref_images: list[str] = []  # Optional outfit/prop/scene refs (<Picture 2>, <Picture 3>...)
    guide_video: str
    role_desc: str
    target_desc: str = ""  # who in <Video 1> gets replaced (essential in multi-person shots)
    custom_prompt: str = ""
    char_type: CharType = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: PromptStyle = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: BlurMode = "none"  # none | head_only | full_body (blurring also wipes bystanders; keep off by default)
    guide_mp: str = "auto"  # auto | 0.23 | <mp>: resolution of the guide video fed to the model
    duration_mode: DurationMode = "preview_5s"  # preview_5s | full
    start_sec: float = 4.0
    size: str = "auto"
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: SwapAudioMode = "auto"  # auto | forced | generate | none
    seed: int = 1489
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""


class SwapPromptPreviewReq(BaseModel):
    """换人页「最终提示词」预览：与提交时服务端拼出来的完全一致（复用 engine.swap_prompt / engine.viggle）。"""
    swap_engine: SwapEngine = "ref2va"
    role_desc: str = ""
    target_desc: str = ""
    char_type: CharType = "realistic"
    prompt_style: PromptStyle = "concise"
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: BlurMode = "none"
    audio_mode: SwapAudioMode = "auto"
    extra_count: int = 0
    pin_frame: int = -1


class BatchJobReq(BaseModel):
    label: str = ""                  # 场景名
    workflow: str = "pika_2step"     # 工作流预设名
    kind: str = ""                   # image | video；留空时按工作流预设的 kind 推断，默认 video
    prompt: str = ""
    refs: list[str] = []             # 参考图绝对路径
    overrides: dict[str, Any] = {}   # seconds/size/steps/seed 等，优先级最高


class BatchSubmitReq(BaseModel):
    jobs: list[BatchJobReq]
    on_error: OnError = "continue"       # continue | stop
