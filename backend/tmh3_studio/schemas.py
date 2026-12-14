# -*- coding: utf-8 -*-
"""兼容层：请求模型已按模块拆到各自包里（Phase 1b），这里只做重新导出，旧的
`from tmh3_studio.schemas import XxxReq` 继续可用。新代码请直接从对应模块导入。"""
from __future__ import annotations

from tmh3_studio.library.schemas import DeleteGalleryReq
from tmh3_studio.llm.schemas import AiWritePromptReq, AnalyzeMediaReq, LlmModelsReq, LlmTestReq, PolishPromptReq
from tmh3_studio.settings.schemas import SettingsReq, UiStateReq
from tmh3_studio.setup.schemas import ComfySetupReq, DownloadReq, NewbieBootstrapReq, NewbieSetupReq, QuantizeReq
from tmh3_studio.tasks.schemas import (
    BatchJobReq,
    BatchSubmitReq,
    ImageGenReq,
    LoraSpec,
    SwapGenReq,
    SwapPromptPreviewReq,
    VideoGenReq,
)
from tmh3_studio.workflows.schemas import WorkflowDeleteReq, WorkflowResolveReq, WorkflowSaveReq

__all__ = [
    "AiWritePromptReq", "AnalyzeMediaReq", "BatchJobReq", "BatchSubmitReq", "ComfySetupReq",
    "DeleteGalleryReq", "DownloadReq", "ImageGenReq", "LlmModelsReq", "LlmTestReq", "LoraSpec",
    "NewbieBootstrapReq", "NewbieSetupReq", "PolishPromptReq", "QuantizeReq", "SettingsReq",
    "SwapGenReq", "SwapPromptPreviewReq", "UiStateReq", "VideoGenReq", "WorkflowDeleteReq",
    "WorkflowResolveReq", "WorkflowSaveReq",
]
