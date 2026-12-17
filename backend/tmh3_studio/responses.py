# -*- coding: utf-8 -*-
"""高频接口的响应模型（Phase 1b）：只用于生成 OpenAPI / 前端类型与出参校验，不改变返回内容。

约定（保证旧前端 / MCP 拿到的 JSON 与以前逐字节等价）：
- 所有模型 `extra="allow"`：声明之外的字段原样透传（旧代码返回的 dict 里还有不少零散字段）。
- 路由统一配 `response_model_exclude_unset=True`：handler 没给的可选字段不会被补成默认值。
- 必填字段 = handler 每次都会返回的字段；有时没有的字段写成 `X | None = None`。
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


class _Open(BaseModel):
    model_config = ConfigDict(extra="allow")


Num = float | int


# ---------- 任务 ----------
class GenResult(_Open):
    kind: str  # image | video | swap
    url: str
    name: str
    orig_url: str | None = None  # 换人：同片段原视频
    engine: str | None = None  # 换人：ref2va | viggle
    size: str | None = None
    gen_seconds: Num | None = None
    start_time_str: str | None = None
    model: str | None = None
    ratio: str | None = None
    prompt: str | None = None
    seed: int | str | None = None
    steps: int | str | None = None
    lora: str | None = None
    duration: Num | None = None
    extend_clip_url: str | None = None  # 视频续写：tela 直接输出的续写段（含衔接的末尾几帧）
    extend_source_url: str | None = None  # 视频续写：原视频
    extend_joined: bool | None = None  # 视频续写：url 是否为「原视频 + 续写」拼好的完整版


class TaskState(_Open):
    running: bool
    task_type: str
    title: str
    progress_text: str
    last_error: str
    last_result: GenResult | None


# ---------- 状态 ----------
class StudioConfig(_Open):
    onboarding_done: bool
    user_mode: str
    models_dir: str
    vram_policy: str  # auto | quality | speed | low_vram
    ram_budget: str = "auto"  # auto | 8gb | 12gb | 16gb | 24gb | <N>gb
    spill_dir: str = ""  # 空 = tela 默认（$TELA_CACHE/spill）
    text_encoder_mode: str = "auto"  # auto（32B，INT4 优先）| plato_2b（极省内存）
    llm_api_base: str
    llm_api_key: str
    llm_model: str
    llm_auto_analyze: bool
    mcp_with_app: bool = True  # MCP 桥接随 TMH3 Studio 一起启动


class DriverInfo(_Open):
    has_gpu: bool | None = None
    gpu_name: str | None = None
    driver_version: str | None = None
    vram_total_gb: Num | None = None
    driver_ok: bool | None = None
    message: str | None = None


class DoctorInfo(_Open):
    gpu_name: str | None = None
    vram_total_gb: Num | None = None
    vram_free_gb: Num | None = None
    vram_tier: str | Num | None = None
    ram_total_gb: Num | None = None


class EnvInfo(_Open):
    root_dir: str
    ram_total_gb: Num | None
    tela_exe_ok: bool
    cublas_ok: bool
    cuda_missing_dlls: list[str]
    driver: DriverInfo
    ffmpeg_ok: bool
    ffmpeg_path: str | None
    doctor: DoctorInfo
    drives: list[Any] = []


class ModelEntry(_Open):
    filename: str
    role: str | None = None
    size_gb: Num | None = None
    precision: str | None = None


class CatalogEntry(_Open):
    id: str
    name: str
    category: str
    filename: str
    installed: bool
    matched_file: str = ""
    size_gb: Num | None = None


class ModelsScan(_Open):
    models_dir: str
    exists: bool
    catalog: list[CatalogEntry] = []
    available_dit: list[ModelEntry] = []
    incompatible_dit: list[ModelEntry] = []
    available_loras: list[ModelEntry] = []
    available_upscales: list[str] = []  # RelayVSR 已装齐的档位：x2 / x4
    available_viggle: list[ModelEntry] = []  # Viggle Remake 换人主模型（不在 available_dit 里）
    ready_for_image: bool = False
    ready_for_video: bool = False
    ready_for_swap: bool = False
    ready_for_viggle: bool = False
    plato_ready: bool = False  # Qwen3-VL 2B + Plato Key 都在


class StatusResponse(_Open):
    config: StudioConfig
    llm_enabled: bool
    env: EnvInfo
    models: ModelsScan
    task: TaskState


class CpuPerf(_Open):
    percent: Num


class MemPerf(_Open):
    used_gb: Num
    total_gb: Num
    percent: Num


class VramPerf(MemPerf):
    gpu_name: str
    has_gpu: bool


class PerformanceResponse(_Open):
    cpu: CpuPerf
    memory: MemPerf
    vram: VramPerf
    time: str
    cached: bool


class EngineCapabilities(_Open):
    ok: bool
    source: str  # cli | version_file | unknown
    version: str
    abi: int | None
    multi_ref_video: bool
    max_ref_videos: int
    max_ref_images: int
    per_video_megapixels: bool
    codec_motion_fix: bool
    codec_ref_lora_required: bool
    spark: bool
    recommended: str
    upgrade_recommended: bool
    anyflow2: bool
    text_spill_regression: bool
    branch_lora_crash: bool
    upscaler: bool
    upscaler_x4: bool
    win_acp_1113: bool
    extend: bool  # tela ≥ 0.5.21：视频续写（--extend）
    oneshot_text_resident: bool  # tela 0.5.21：文本编码器常驻内存（#385）
    ram_budget: bool  # tela ≥ 0.5.18：--ram-budget / --spill-dir
    plato_key: bool  # tela ≥ 0.5.19：--plato-key（2B 极省内存）
    preview_linear: bool  # tela ≥ 0.5.22：--preview linear
    wddm_vram_floor: bool  # tela 0.5.22：Windows 显存预留（#411）
    notes: list[str]


# ---------- 批次队列 ----------
class BatchItem(_Open):
    id: str
    index: int
    label: str
    workflow: str | None
    status: str  # waiting | queued | running | done | failed | cancelled
    error: str | None
    elapsed: Num | None
    result: GenResult | None
    result_exists: bool
    params: dict[str, Any]
    retry_of: str | None
    progress: int
    progress_stage: str | None
    source: str  # local | mcp | unknown
    kind: str | None


class BatchState(_Open):
    batch_id: str
    status: str
    total: int
    items: list[BatchItem]
    created_at: str | None = None
    finished_at: str | None = None
    on_error: str | None = None


class BatchSummary(_Open):
    batch_id: str
    status: str
    total: int
    done: int
    failed: int
    cancelled: int
    created_at: str | None
    finished_at: str | None
    is_current: bool


class BatchListResponse(_Open):
    batches: list[BatchSummary]
    total: int
    page: int
    page_size: int
    has_more: bool


# ---------- 作品库 ----------
class LibraryItem(_Open):
    kind: str  # image | video | swap
    name: str
    url: str
    thumb_url: str
    mtime: Num
    time_str: str
    date_key: str | None = None  # /api/library
    orig_url: str | None = None  # /api/gallery：换人原片
    size_mb: Num | None = None
    start_time_str: str | None = None
    prompt: str | None = None
    duration: Num | None = None


class LibraryPage(_Open):
    items: list[LibraryItem]
    total: int
    offset: int
    limit: int


class GalleryResponse(_Open):
    items: list[LibraryItem]


# ---------- 工作流预设 ----------
class WorkflowPreset(_Open):
    label: str | None = None
    kind: str | None = None  # image | video | swap
    checkpoint: str | None = None
    loras: list[dict[str, Any]] | None = None
    defaults: dict[str, Any] | None = None
    engine: dict[str, Any] | None = None


class WorkflowsResponse(_Open):
    version: int | None = None
    workflows: dict[str, WorkflowPreset]


# ---------- 首次配置向导 ----------
class BundleModel(_Open):
    id: str
    name: str
    size_gb: Num
    installed: bool


class HardwareReport(_Open):
    gpu_name: str
    has_gpu: bool
    driver_version: str
    driver_ok: bool
    vram_total_gb: Num
    ram_total_gb: Num
    vram_tier: str  # 4G | 6G | 8G | 12G | 16G | >16G | unknown
    gpu_support: str  # ok | source_build | unsupported | unknown
    vram_budget: str  # 实际会传的 --vram-budget，auto = 不传
    tela_version: str
    tela_recommended: str
    tela_upgrade: bool
    cuda_ok: bool
    ffmpeg_ok: bool
    models_dir: str
    disk_free_gb: Num
    onboarding_done: bool
    bundle: str
    bundle_models: list[BundleModel]
    download_gb: Num
    suggested_text_encoder: str  # auto | plato_2b
    suggested_ram_budget: str
    video_max_res: int
    video_max_seconds: int
    warnings: list[str]


# ---------- MCP ----------
class McpLogResponse(_Open):
    path: str
    exists: bool
    lines: int
    text: str
    size: int
    modified: str
    errors: int  # 这段日志里像错误的行数


class McpAutostartResponse(_Open):
    enabled: bool
    command: str
    script: str
    supported: bool  # 只有 Windows 支持开机自启
