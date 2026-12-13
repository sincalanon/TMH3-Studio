# -*- coding: utf-8 -*-
"""schemas — split from legacy studio/app.py."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel

# ==============================================================================
# API Models
# ==============================================================================
class ComfySetupReq(BaseModel):
    path: str


class NewbieSetupReq(BaseModel):
    path: str


class NewbieBootstrapReq(BaseModel):
    path: str
    bundle: str = "auto"  # auto | newbie_ms | newbie_lite


class DownloadReq(BaseModel):
    model_ids: list[str]


class QuantizeReq(BaseModel):
    src_checkpoint: str
    dst_filename: str = "minimax-h3-ref2va-local-int4.safetensors"


class SettingsReq(BaseModel):
    models_dir: str | None = None
    vram_policy: str | None = None
    llm_api_base: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_auto_analyze: bool | None = None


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
    mode: str = "image"  # image | video_standard | video_multiref | video_fl2va
    images: list[str] = []  # uploaded reference images, in <Picture 1..N> order
    frame_role: str = ""  # video_fl2va with a single picture: "first" or "last"
    other_refs: list[str] = []  # tags of references the model cannot look at, e.g. ["<Video 1>", "<Audio 1>"]
    user_text: str = ""  # optional notes in any language; may be empty


class PolishPromptReq(BaseModel):
    mode: str  # image | video_base | video_multiref | video_fl2va | swap
    raw_text: str
    has_ref_image: bool = False
    blur_mode: str = "none"
    keep_bg: bool = True
    char_type: str = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: str = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    extra_ref_count: int = 0
    target_desc: str = ""  # who in <Video 1> gets replaced (essential in multi-person shots)


class LoraSpec(BaseModel):
    path: str
    weight: float = 1.0
    mode: str = ""  # "" | fold | branch | ref


class ImageGenReq(BaseModel):
    workflow: str = ""  # 工作流预设名，非空时在 API 层展开为下列参数
    checkpoint: str = "auto"
    lora: str = "none"
    loras: list[LoraSpec] = []  # 多 LoRA（工作流预设用），非空时优先于单 lora
    prompt: str
    aspect: str = "9:16"  # 9:16 | 16:9 | 3:4 | 1:1
    megapixels: str = "4mp"  # 4mp | 8mp | 16mp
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
    video_submode: str = "standard"  # standard | multiref | fl2va
    ref_image: str = ""
    ref_items: list[str] = []  # Mixed multi-modal refs: images (<Picture N>), videos (<Video N>), audio (<Audio N>)
    ref_items_mp: list[str] = []  # 与 ref_items 等长的可选分辨率（如 "0.23mp"），空串 = 自动；视频即 --ref clip.mp4:Xmp
    first_frame: str = ""
    last_frame: str = ""
    audio_file: str = ""  # Optional external soundtrack/voice file for --audio <path>
    size: str = "1280x704"
    seconds: int = 5
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: str = "generate"  # generate | forced | custom_file | none
    seed: int = -1
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""
    accel: str = "auto"  # auto = 按 LoRA 自动 | anyflow2 = NVIDIA AnyFlow 2.0 四步加速（tela ≥ 0.5.6）
    upscale: str = "off"  # off | x2 | x4：生成后用 RelayVSR 超分（x2 需 tela ≥ 0.5.19，x4 需 ≥ 0.5.20）


class SwapGenReq(BaseModel):
    swap_engine: str = "ref2va"  # ref2va = H3 Ref2VA 换人（默认，原有链路）| viggle = Viggle Remake（原视频不用打码）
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
    char_type: str = "realistic"  # realistic | cartoon_3d | anime
    prompt_style: str = "concise"  # concise | h3_6section
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: str = "none"  # none | head_only | full_body (blurring also wipes bystanders; keep off by default)
    guide_mp: str = "auto"  # auto | 0.23 | <mp>: resolution of the guide video fed to the model
    duration_mode: str = "preview_5s"  # preview_5s | full
    start_sec: float = 4.0
    size: str = "auto"
    steps: int = 0  # 0 = auto; >0 = exact user steps!
    audio_mode: str = "auto"  # auto | forced | generate | none
    seed: int = 1489
    engine: dict = {}  # 引擎参数覆盖（来自工作流预设）
    extra_args: str = ""


class SwapPromptPreviewReq(BaseModel):
    """换人页「最终提示词」预览：与提交时服务端拼出来的完全一致（复用 engine.swap_prompt / engine.viggle）。"""
    swap_engine: str = "ref2va"
    role_desc: str = ""
    target_desc: str = ""
    char_type: str = "realistic"
    prompt_style: str = "concise"
    is_turnaround: bool = False
    keep_bg: bool = True
    blur_mode: str = "none"
    audio_mode: str = "auto"
    extra_count: int = 0
    pin_frame: int = -1


class UiStateReq(BaseModel):
    machine: str = ""
    state: dict[str, Any] = {}


class DeleteGalleryReq(BaseModel):
    kind: str  # swap | video | image
    name: str


class WorkflowSaveReq(BaseModel):
    name: str
    config: dict[str, Any]


class WorkflowDeleteReq(BaseModel):
    name: str


class WorkflowResolveReq(BaseModel):
    name: str
    base: dict[str, Any] = {}  # 请求级覆盖：prompt / refs / overrides


# ==============================================================================
# Batch Queue API（单 GPU 串行队列）
# ==============================================================================
class BatchJobReq(BaseModel):
    label: str = ""                  # 场景名
    workflow: str = "pika_2step"     # 工作流预设名
    kind: str = ""                   # image | video；留空时按工作流预设的 kind 推断，默认 video
    prompt: str = ""
    refs: list[str] = []             # 参考图绝对路径
    overrides: dict[str, Any] = {}   # seconds/size/steps/seed 等，优先级最高


class BatchSubmitReq(BaseModel):
    jobs: list[BatchJobReq]
    on_error: str = "continue"       # continue | stop
