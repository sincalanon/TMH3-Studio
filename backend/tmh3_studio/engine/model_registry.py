# -*- coding: utf-8 -*-
"""Model registry, safetensors pruned-header inspector, and dual-source downloader."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import struct
from typing import Any

# Complete verified model catalog with ModelScope priority + HF-Mirror fallback
MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen3vl_int4",
        "name": "Qwen3-VL 32B 多模态文本编码器 (INT4 · W4A8)",
        "category": "text_encoders",
        "filename": "qwen3vl_32b_minimax_h3_int4.safetensors",
        "alt_filenames": [],
        "size_gb": 14.73,
        "required_for": ["newbie_lite", "image_only"],
        "badge": "8G 以内显卡默认",
        "desc": "sfumato 校准的 4 bit 版，比 INT8 小一半（14.7 GB），提示词编码更快；tela 自动优先使用，内存不够时从 NVMe 溢出流式加载。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "text_encoders/qwen3vl_32b_minimax_h3_int4.safetensors",
    },
    {
        "id": "qwen3vl_int8",
        "name": "Qwen3-VL 32B 多模态文本编码器 (INT8)",
        "category": "text_encoders",
        "filename": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 27.1,
        "required_for": ["base"],
        "badge": "可选 · 魔搭满速",
        "desc": "官方 INT8 ConvRot 版（27.1 GB），魔搭直连下载快；已装 INT4 时 tela 优先用 INT4，二选一即可。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
    },
    {
        "id": "qwen3vl_2b_plato",
        "name": "Qwen3-VL 2B 文本编码器（极省内存）",
        "category": "text_encoders",
        "filename": "qwen3vl_2b_instruct.safetensors",
        "alt_filenames": [],
        "size_gb": 4.26,
        "required_for": [],
        "badge": "可选 · 极省内存 · tela ≥ 0.5.19",
        "desc": "配合「Plato Key 2B」替代 32B 编码器，磁盘与内存占用小一个量级；画面与 32B 不完全一致。需在『设置』把文本编码器改为「极省内存」。",
        "ms_repo": "Qwen/Qwen3-VL-2B-Instruct",
        "ms_path": "model.safetensors",
        "hf_repo": "Qwen/Qwen3-VL-2B-Instruct",
        "hf_path": "model.safetensors",
    },
    {
        "id": "plato_key_2b",
        "name": "Plato Key 2B → 32B 映射",
        "category": "plato_keys",
        "filename": "qwen3vl_2b_to_h3_32b_ridge.safetensors",
        "alt_filenames": [],
        "size_gb": 0.04,
        "required_for": [],
        "badge": "可选 · 极省内存 · tela ≥ 0.5.19",
        "desc": "sfumato 官方标定的 42 MB 线性映射，把 2B 编码器的输出投到 MiniMax-H3 的 5120 维空间。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/tela-showcase",
        "hf_repo_type": "dataset",
        "hf_path": "plato-keys/keys/qwen3vl_2b_to_h3_32b_ridge.safetensors",
    },
    {
        "id": "video_vae_fp16",
        "name": "3D 视频编码器 VAE (FP16)",
        "category": "vae",
        "filename": "minimax_h3_video_vae_fp16.safetensors",
        "alt_filenames": [],
        "size_gb": 4.8,
        "required_for": ["base", "newbie_lite"],
        "badge": "必装核心",
        "desc": "用于参考图与引导视频编码及高精度回退解码。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_video_vae_fp16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_video_vae_fp16.safetensors",
    },
    {
        "id": "video_vae_int8",
        "name": "3D 视频极速解码器 VAE (INT8)",
        "category": "vae",
        "filename": "minimax_h3_video_vae_int8_convrot.safetensors",
        "alt_filenames": [],
        "size_gb": 2.4,
        "required_for": ["base", "newbie_lite"],
        "badge": "必装核心",
        "desc": "开启 TileShare 极速分块解码，显存占用仅 ~1.2GB 且防爆显存。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_video_vae_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_video_vae_int8_convrot.safetensors",
    },
    {
        "id": "audio_vae_fp32",
        "name": "BigVGAN 32kHz 立体声音频 VAE",
        "category": "vae",
        "filename": "minimax_h3_audio_vae_fp32.safetensors",
        "alt_filenames": [],
        "size_gb": 0.5,
        "required_for": ["base", "newbie_lite"],
        "badge": "必装核心",
        "desc": "原生同步生成立体声环境音、音乐与人物口型语音。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "vae/minimax_h3_audio_vae_fp32.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "vae/minimax_h3_audio_vae_fp32.safetensors",
    },
    {
        "id": "image_vae_2d",
        "name": "高清生图专用 2D Image VAE",
        "category": "vae",
        "filename": "ostris_h3_image_vae_fp16.safetensors",
        "alt_filenames": ["minimax_h3_image_vae_fp16.safetensors"],
        "size_gb": 1.11,
        "required_for": ["newbie_lite", "image_only"],
        "badge": "生图必装轻量VAE",
        "desc": "拍 4MP–16MP 照片自动调用，解码快 8 倍且彻底消除皮肤网格纹。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "ostris/ostris_h3_image_vae",
        "hf_path": "ostris_h3_image_vae_fp16.safetensors",
    },
    {
        "id": "dit_ref2va_int4",
        "name": "Sfumato Ref2VA 全能主模型 (INT4 · 1秒秒开)",
        "category": "diffusion_models",
        "filename": "minimax-h3-ref2va-int4.safetensors",
        "alt_filenames": ["minimax-h3-ref2va-v1.3-int4.safetensors"],
        "size_gb": 11.77,
        "required_for": ["newbie_lite"],
        "badge": "8G 以内显卡首选",
        "desc": "基于 Singularity 剪枝精调，同时支持生图、图生视频与极速换人（W4A8/INT4）。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-ref2va-int4.safetensors",
    },
    {
        "id": "dit_fl2va_int4",
        "name": "Sfumato FL2VA 首尾帧/文生有声主模型 (INT4 · 均衡音画校准)",
        "category": "diffusion_models",
        "filename": "minimax-h3-fl2va-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.78,
        "required_for": [],
        "badge": "首尾帧/口型推荐",
        "desc": "专为纯文生视频、首帧/首尾帧过渡 (FL2VA) 与精准口型语音校准的 11.8GB 极速底座。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-fl2va-int4.safetensors",
    },
    {
        "id": "dit_image_int4",
        "name": "Sfumato H3-Image 原生 16MP 6步生图底座 (INT4)",
        "category": "diffusion_models",
        "filename": "minimax-h3-image-int4.safetensors",
        "alt_filenames": [],
        "size_gb": 11.79,
        "required_for": ["image_only"],
        "badge": "16MP超清专用",
        "desc": "原生 6 步 PDD 极速直出 4MP–16.8MP 商业级超清大图，支持单图与多图参考。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "sfumato-ai/MiniMax-H3-INT4",
        "hf_path": "dit/minimax-h3-image-int4.safetensors",
    },
    {
        "id": "dit_singularity_int8",
        "name": "Singularity v1.3 增强版换人主模型 (INT8 · 魔搭直连)",
        "category": "diffusion_models",
        "filename": "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
        "alt_filenames": [],
        "size_gb": 21.0,
        "required_for": [],
        "badge": "进阶换人增强",
        "desc": "社区口碑极佳的精调融合底座，远景人脸还原、抗动态模糊与换人遵循度更强。",
        "ms_repo": "zhouwenbin1994/Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8",
        "ms_path": "Minimax-h3_Singularity_ref2va_Pruned_v1.3_int8.safetensors",
        "hf_repo": None,
        "hf_path": None,
    },
    {
        "id": "dit_fl2va_int8",
        "name": "官方 FL2VA 纯文生/首尾帧主模型 (INT8 · 魔搭直连)",
        "category": "diffusion_models",
        "filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "alt_filenames": ["minimax-h3-fl2va-int4.safetensors"],
        "size_gb": 21.0,
        "required_for": [],
        "badge": "纯文生视频底座",
        "desc": "专攻纯文字生有声视频（T2V）与首尾帧过渡控制，支持 Pika 与 pi-H3 加速。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors",
    },
    {
        "id": "lora_pika_ref2va_6step",
        "name": "Pika Flex 6 步极速换人/图生视频 LoRA",
        "category": "loras",
        "filename": "pika_h3_flex_ref2va_v1_bf16.safetensors",
        "alt_filenames": ["pika_h3_flex_turbo_8step_hd_ref2va.safetensors"],
        "size_gb": 1.96,
        "required_for": ["base", "newbie_lite"],
        "badge": "必装加速器",
        "desc": "将参考换人与图生视频采样步数压缩到 6 步极速出片，魔搭阿里云直连。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "loras/pika_h3_flex_ref2va_v1_bf16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "loras/pika_h3_flex_ref2va_v1_bf16.safetensors",
    },
    {
        "id": "lora_anyflow2_ref2va_4step",
        "name": "AnyFlow 2.0 四步加速 LoRA（参考/图生）",
        "category": "loras",
        "filename": "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
        "size_gb": 2.78,
        "required_for": [],
        "badge": "可选加速 · tela ≥ 0.5.6",
        "desc": "NVIDIA AnyFlow 2.0 四步蒸馏（Apache-2.0），视频页选「AnyFlow 2.0 四步」时用于单图 / 多参出片。",
        "hf_repo": "sfumato-ai/AnyFlow2-H3-safetensors",
        "hf_path": "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
    },
    {
        "id": "lora_anyflow2_t2va_4step",
        "name": "AnyFlow 2.0 四步加速 LoRA（文生/首尾帧）",
        "category": "loras",
        "filename": "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
        "size_gb": 2.78,
        "required_for": [],
        "badge": "可选加速 · tela ≥ 0.5.6",
        "desc": "NVIDIA AnyFlow 2.0 四步蒸馏（Apache-2.0），视频页选「AnyFlow 2.0 四步」时用于纯文生与首尾帧出片。",
        "hf_repo": "sfumato-ai/AnyFlow2-H3-safetensors",
        "hf_path": "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
    },
    {
        "id": "viggle_remake_swap_int4",
        "name": "Viggle Remake 换人模型 INT4（低显存）",
        "category": "diffusion_models",
        "filename": "viggle-remake-swap-int4.safetensors",
        "size_gb": 11.78,
        "required_for": [],
        "badge": "换人页 Viggle 模式 · 小显存",
        "desc": "视频换人「Viggle Remake」模式的主模型（sfumato 校准的 W4A8 版），所有 20/30/40/50 系可用，许可见 Viggle/Viggle-Remake。",
        "ms_repo": "",
        "ms_path": "",
        "hf_repo": "sfumato-ai/Viggle-Remake-INT4",
        "hf_path": "dit/viggle-remake-swap-int4.safetensors",
    },
    {
        "id": "upscaler_relayvsr_x2",
        "name": "RelayVSR 2× 超分模型",
        "category": "upscale_models",
        "filename": "relayvsr_x2_lightx2v_int8_convrot.safetensors",
        "size_gb": 5.16,
        "required_for": [],
        "badge": "可选超分 · tela ≥ 0.5.19",
        "desc": "视频页「超分 2×」用（需同时下载 RelayVSR 2× Flash VAE），Apache-2.0。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "diffusion_models/relayvsr_x2_lightx2v_int8_convrot.safetensors",
    },
    {
        "id": "upscaler_relayvsr_x2_vae",
        "name": "RelayVSR 2× Flash VAE",
        "category": "vae",
        "filename": "relayvsr_flash_vae_x2_fp32.safetensors",
        "size_gb": 0.13,
        "required_for": [],
        "badge": "可选超分 · tela ≥ 0.5.19",
        "desc": "RelayVSR 2× 超分的解码器，和 2× 超分模型配套。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "vae/relayvsr_flash_vae_x2_fp32.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "vae/relayvsr_flash_vae_x2_fp32.safetensors",
    },
    {
        "id": "upscaler_relayvsr_x4",
        "name": "RelayVSR 4× 超分模型",
        "category": "upscale_models",
        "filename": "relayvsr_x4_int8_convrot.safetensors",
        "size_gb": 5.16,
        "required_for": [],
        "badge": "可选超分 · tela ≥ 0.5.20",
        "desc": "视频页「超分 4×」用（需同时下载 RelayVSR 4× Flash VAE），Apache-2.0。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "diffusion_models/relayvsr_x4_int8_convrot.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "diffusion_models/relayvsr_x4_int8_convrot.safetensors",
    },
    {
        "id": "upscaler_relayvsr_x4_vae",
        "name": "RelayVSR 4× Flash VAE",
        "category": "vae",
        "filename": "relayvsr_flash_vae_x4_fp32.safetensors",
        "size_gb": 0.13,
        "required_for": [],
        "badge": "可选超分 · tela ≥ 0.5.20",
        "desc": "RelayVSR 4× 超分的解码器，和 4× 超分模型配套。",
        "ms_repo": "Comfy-Org/RelayVSR",
        "ms_path": "vae/relayvsr_flash_vae_x4_fp32.safetensors",
        "hf_repo": "Comfy-Org/RelayVSR",
        "hf_path": "vae/relayvsr_flash_vae_x4_fp32.safetensors",
    },
    {
        "id": "lora_pika_fl2va_6step",
        "name": "Pika Flex 6 步纯文生视频加速 LoRA",
        "category": "loras",
        "filename": "pika_h3_flex_fl2va_v1_bf16.safetensors",
        "alt_filenames": ["pika_h3_flex_turbo_8step_hd_fl2va.safetensors"],
        "size_gb": 1.96,
        "required_for": [],
        "badge": "文生视频加速",
        "desc": "配合 FL2VA 主模型实现 6 步极速文生有声视频。",
        "ms_repo": "Comfy-Org/MiniMax-H3",
        "ms_path": "loras/pika_h3_flex_fl2va_v1_bf16.safetensors",
        "hf_repo": "Comfy-Org/MiniMax-H3",
        "hf_path": "loras/pika_h3_flex_fl2va_v1_bf16.safetensors",
    },
    {
        "id": "lora_codecopsd",
        "name": "CodecOPSD 换人参考 Token 裁剪加速器",
        "category": "loras",
        "filename": "codecopsd_minimax_h3_ref2va.safetensors",
        "alt_filenames": [],
        "size_gb": 2.6,
        "required_for": [],
        "badge": "可选双倍狂飙",
        "desc": "自动剪除 70% 冗余参考 Token，让 Ref2VA 换人去噪速度再快约 1.8 倍。",
        "ms_repo": None,
        "ms_path": None,
        "hf_repo": "HikariDawn/CodecOPSD-H3-Ref2VA",
        "hf_path": "codecopsd_minimax_h3_ref2va.safetensors",
    },
]


NON_H3_MODEL_KEYWORDS = (
    "flux",
    "klein",
    "wan2",
    "wan_",
    "ltx",
    "hunyuan",
    "qwen_image",
    "qwen-image",
    "qwen2",
    "qwen3.5",
    "z_image",
    "z-image",
    "sdxl",
    "sd3",
    "sd15",
    "cosmos",
    "mochi",
    "cogvideo",
    "ace_step",
    "music3",
    "controlnet",
    "pony",
    "illustrious",
)

LEGAL_TELA_LORA_SUFFIXES = (
    ".lora_A.weight",
    ".lora_B.weight",
    ".lora_down.weight",
    ".lora_up.weight",
    ".alpha",
)


def is_non_h3_safetensors(file_name_low: str, keys: list[str]) -> bool:
    if any(kw in file_name_low for kw in NON_H3_MODEL_KEYWORDS):
        return True
    sample_keys = keys[:80]
    if any(
        ("double_blocks." in k or "single_blocks." in k or "down_blocks." in k or "up_blocks." in k or "input_blocks." in k or "transformer_blocks." in k or "lora_te" in k)
        for k in sample_keys
    ):
        return True
    has_h3_name = any(w in file_name_low for w in ("minimax", "h3", "singularity", "pika", "ref2v", "fl2v", "codecopsd"))
    has_h3_keys = any(("adaln_t_table" in k or "audio_proj" in k or "blocks.40." in k) for k in keys)
    return not (has_h3_name or has_h3_keys)


def inspect_h3_lora_header(file_path: Path) -> dict[str, Any]:
    """Strictly validates that a .safetensors file in loras/ is a genuine Tela-compatible MiniMax-H3 LoRA (<1ms)."""
    res = {"valid_tela_lora": False, "is_h3_family": False, "role": "any", "reason": ""}
    name_low = file_path.name.lower()
    if "dwd_adapter" in name_low:
        res["is_h3_family"] = True
        res["reason"] = "pi-H3 DWD 适配器（非标准 LoRA，不能通过 --lora 加载）"
        return res
    try:
        with open(file_path, "rb") as f:
            raw_len = f.read(8)
            if len(raw_len) < 8:
                return res
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len <= 0 or header_len > 100 * 1024 * 1024:
                return res
            header = json.loads(f.read(header_len).decode("utf-8", errors="replace"))
        keys = [k for k in header.keys() if k != "__metadata__"]
        if not keys:
            return res
        if is_non_h3_safetensors(name_low, keys):
            return res
        res["is_h3_family"] = True
        # Tela lora/stack.cpp strictly requires EVERY tensor key to end with one of LEGAL_TELA_LORA_SUFFIXES!
        bad_keys = [k for k in keys if not k.endswith(LEGAL_TELA_LORA_SUFFIXES)]
        if bad_keys:
            res["reason"] = f"含非标准 LoRA 权重层 ({bad_keys[0]})，属于 ComfyUI 专属 Patch，Tela 不支持"
            return res
        if "codecopsd" in name_low:
            res["role"] = "codecopsd"
        elif "fl2v" in name_low or "t2va" in name_low:
            res["role"] = "fl2va"
        elif "ref2v" in name_low:
            res["role"] = "ref2va"
        else:
            res["role"] = "any"
        res["valid_tela_lora"] = True
        return res
    except Exception:
        return res


def inspect_safetensors_header(file_path: Path) -> dict[str, Any]:
    """Reads only the JSON header of a .safetensors file (<2ms) to check Tela compatibility."""
    info = {
        "valid": False,
        "is_tela_compatible": True,
        "has_adaln_table": False,
        "is_sfumato_int4": False,
        "reason": "",
    }
    try:
        with open(file_path, "rb") as f:
            raw_len = f.read(8)
            if len(raw_len) < 8:
                info["reason"] = "文件损坏或未下载完整"
                return info
            header_len = struct.unpack("<Q", raw_len)[0]
            if header_len <= 0 or header_len > 100 * 1024 * 1024:
                info["reason"] = "非标准 safetensors 文件头"
                return info
            header_bytes = f.read(header_len)
        header = json.loads(header_bytes.decode("utf-8", errors="replace"))
        info["valid"] = True
        keys = [k for k in header.keys() if k != "__metadata__"]
        info["is_h3_family"] = not is_non_h3_safetensors(file_path.name.lower(), keys)

        has_adaln_table = any("adaln_t_table" in k for k in keys)
        has_time_embedder = any("time_embedder." in k for k in keys)
        has_int4_markers = any(
            ("qweight" in k or "svd_" in k or "smooth" in k or "int4" in file_path.name.lower())
            for k in keys[:60]
        ) or ("int4" in file_path.name.lower())

        info["has_adaln_table"] = has_adaln_table
        info["is_sfumato_int4"] = has_int4_markers and ("int4" in file_path.name.lower())

        # Only diffusion_models need the pruned adaln_t_table check
        if has_time_embedder and not has_adaln_table and not info["is_sfumato_int4"]:
            info["is_tela_compatible"] = False
            info["reason"] = "未剪枝原版（缺 adaln_t_table），Tela 不支持，请用带 pruned 或 int4 的模型"
        return info
    except Exception as exc:
        info["reason"] = f"读取头部失败: {exc}"
        return info


def flatten_subfolders_with_hardlinks(models_dir: Path) -> list[str]:
    """Maps nested .safetensors inside vae/ and loras/ subfolders to category root via 0-byte HardLinks."""
    linked: list[str] = []
    for sub in ("vae", "loras", "diffusion_models", "text_encoders"):
        cat_dir = models_dir / sub
        if not cat_dir.is_dir():
            continue
        for p in cat_dir.rglob("*.safetensors"):
            if p.parent == cat_dir:
                continue
            dst = cat_dir / p.name
            if dst.exists():
                continue
            try:
                os.link(str(p), str(dst))
                linked.append(f"{sub}/{p.name} <- {p.relative_to(cat_dir)}")
            except OSError:
                # Fallback if filesystem doesn't support hardlinks
                try:
                    shutil.copy2(str(p), str(dst))
                    linked.append(f"{sub}/{p.name} (已复制)")
                except OSError:
                    pass
    return linked


def scan_models_directory(models_dir: Path | None) -> dict[str, Any]:
    """Scans the configured models directory and returns catalog statuses + discovered local weights."""
    result: dict[str, Any] = {
        "models_dir": str(models_dir) if models_dir else "",
        "exists": bool(models_dir and models_dir.is_dir()),
        "catalog": [],
        "available_dit": [],
        "incompatible_dit": [],
        "available_loras": [],
        "available_upscales": [],  # RelayVSR 档位（"x2"/"x4"），DiT 与 Flash VAE 都在才算
        "available_viggle": [],  # Viggle Remake 换人主模型（不混进普通 H3 主模型列表）
        "ready_for_image": False,
        "ready_for_video": False,
        "ready_for_swap": False,
        "ready_for_viggle": False,
        "plato_ready": False,  # Qwen3-VL 2B + Plato Key 都在（极省内存模式可用）
    }
    if not models_dir or not models_dir.is_dir():
        for item in MODEL_CATALOG:
            entry = dict(item)
            entry["installed"] = False
            entry["matched_file"] = ""
            result["catalog"].append(entry)
        return result

    # Inspect catalog items
    for item in MODEL_CATALOG:
        cat_dir = models_dir / item["category"]
        candidates = [item["filename"]] + list(item.get("alt_filenames", []))
        matched = ""
        for cand in candidates:
            p = cat_dir / cand
            if p.is_file() and p.stat().st_size > 1024 * 1024:
                if item["category"] == "diffusion_models":
                    h = inspect_safetensors_header(p)
                    if not h["is_tela_compatible"]:
                        continue
                matched = cand
                break
        entry = dict(item)
        entry["installed"] = bool(matched)
        entry["matched_file"] = matched
        result["catalog"].append(entry)

    from tmh3_studio.engine.upscale import available_upscales

    result["available_upscales"] = available_upscales(str(models_dir))

    # Scan local diffusion_models: ONLY include MiniMax-H3 family models (ignore Flux/Wan/SDXL in shared ComfyUI!)
    dit_dir = models_dir / "diffusion_models"
    if dit_dir.is_dir():
        for p in sorted(dit_dir.glob("*.safetensors")):
            if p.stat().st_size < 10 * 1024 * 1024:
                continue
            name_low = p.name.lower()
            if "viggle" in name_low:
                if "swap" in name_low:
                    result["available_viggle"].append({
                        "filename": p.name,
                        "size_gb": round(p.stat().st_size / (1024**3), 2),
                        "precision": "int4" if "int4" in name_low else ("nvfp4" if "nvfp4" in name_low else "int8"),
                    })
                continue  # Viggle 权重只能配 --preset viggle-remake，别让视频页 / Ref2VA 自动选到
            h = inspect_safetensors_header(p)
            if not h.get("is_h3_family", False):
                continue
            if "ref2va" in name_low or "singularity" in name_low:
                role = "ref2va"
            elif "fl2va" in name_low:
                role = "fl2va"
            elif "image" in name_low:
                role = "image"
            else:
                role = "general"
            precision = "int4" if "int4" in name_low else ("int8" if "int8" in name_low else "other")
            rec = {
                "filename": p.name,
                "size_gb": round(p.stat().st_size / (1024**3), 2),
                "role": role,
                "precision": precision,
                "compatible": h["is_tela_compatible"] and precision in ("int4", "int8"),
                "reason": h["reason"] or ("" if precision in ("int4", "int8") else "非 INT4/INT8 量化格式（如 BF16/FP8 原版）"),
            }
            if rec["compatible"]:
                result["available_dit"].append(rec)
            else:
                result["incompatible_dit"].append(rec)

        # Prioritize ref2va & fl2va video checkpoints ahead of image-only checkpoints
        role_order = {"ref2va": 0, "fl2va": 1, "general": 2, "image": 3}
        result["available_dit"].sort(key=lambda d: (role_order.get(d["role"], 9), 0 if "pika" in d["filename"].lower() or "minimax" in d["filename"].lower() else 1, d["filename"].lower()))

    lora_dir = models_dir / "loras"
    if lora_dir.is_dir():
        for p in sorted(lora_dir.glob("*.safetensors")):
            if p.stat().st_size <= 1024 * 1024:
                continue
            lh = inspect_h3_lora_header(p)
            if lh["valid_tela_lora"]:
                result["available_loras"].append({
                    "filename": p.name,
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": lh["role"],
                })
            elif lh["is_h3_family"] and lh["reason"]:
                result["incompatible_dit"].append({
                    "filename": f"loras/{p.name}",
                    "size_gb": round(p.stat().st_size / (1024**3), 2),
                    "role": "lora",
                    "precision": "other",
                    "compatible": False,
                    "reason": lh["reason"],
                })
        # Prioritize official Pika Flex 6-step LoRAs first!
        result["available_loras"].sort(key=lambda x: (0 if "pika_h3_flex" in x["filename"].lower() else 1, x["filename"].lower()))

    cat_map = {c["id"]: c["installed"] for c in result["catalog"]}
    plato_ok = cat_map.get("qwen3vl_2b_plato", False) and cat_map.get("plato_key_2b", False)
    qwen_ok = cat_map.get("qwen3vl_int4", False) or cat_map.get("qwen3vl_int8", False) or plato_ok
    result["plato_ready"] = plato_ok
    vid_vae_ok = cat_map.get("video_vae_fp16", False) and cat_map.get("video_vae_int8", False)
    img_vae_ok = cat_map.get("image_vae_2d", False) or vid_vae_ok
    has_any_dit = len(result["available_dit"]) > 0
    has_ref2va_dit = any(d["role"] == "ref2va" for d in result["available_dit"])

    result["ready_for_image"] = qwen_ok and img_vae_ok and has_any_dit
    result["ready_for_video"] = qwen_ok and vid_vae_ok and cat_map.get("audio_vae_fp32", False) and has_any_dit
    result["ready_for_swap"] = qwen_ok and vid_vae_ok and cat_map.get("audio_vae_fp32", False) and has_ref2va_dit
    result["ready_for_viggle"] = qwen_ok and vid_vae_ok and cat_map.get("audio_vae_fp32", False) and bool(result["available_viggle"])
    return result
