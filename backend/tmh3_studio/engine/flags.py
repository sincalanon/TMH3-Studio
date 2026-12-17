# -*- coding: utf-8 -*-
"""engine.flags — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import shlex
import subprocess

from tmh3_studio.core.paths import BIN_DIR, OUTPUT_DIR, TELA_EXE
from tmh3_studio.core.system import compute_vram_budget_flags
from tmh3_studio.engine.model_registry import scan_models_directory
from tmh3_studio.tasks.manager import TASKS
from tmh3_studio.updates.service import spark_supported

def align32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def seconds_to_h3_frames(sec: float) -> int:
    """Snaps seconds @ 24fps onto MiniMax-H3's 5k+2 latent frame grid (e.g., 3s->72/73, 5s->122, 10s->242, 15s->362)."""
    if sec <= 3.2:
        return 73
    k = max(14, int(round((sec * 24 - 2) / 5.0)))
    return 5 * k + 2


def resolve_auto_checkpoint_and_lora(
    models_dir: str,
    requested_ckpt: str,
    requested_lora: str,
    prefer_role: str,  # "ref2va" | "fl2va" | "image"
) -> tuple[str, str]:
    """Resolves 'auto' checkpoint/LoRA while 100% respecting any explicit user selection!"""
    scan = scan_models_directory(Path(models_dir) if models_dir else None)
    dits = scan.get("available_dit", [])
    loras = scan.get("available_loras", [])

    # 1. Checkpoint: ONLY auto-pick when requested_ckpt is empty or 'auto'
    if not requested_ckpt or requested_ckpt == "auto":
        # 8G 以内显卡方向：同角色里优先 INT4（11.8 GB，内存 / 显存都更省），没有再用 INT8
        dits = sorted(dits, key=lambda d: 0 if "int4" in d["filename"].lower() else 1)
        if prefer_role == "fl2va":
            picked = next((d["filename"] for d in dits if d["role"] == "fl2va"), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] != "image"), "")
        elif prefer_role == "ref2va":
            # 优先 convrot 版本：实测 Minimax-h3_Singularity_ref2va_v2_Pruned_int8
            # 会把 <d> 里的中文台词烧成画面字幕；而 8899 ComfyUI 链路使用的
            # minimax_h3_ref2va_pruned_int8_convrot 画面干净。同一提示词/seed/参数
            # 单变量对比已确认字幕差异来自 checkpoint，不是提示词或 LoRA。
            # 用户显式指定 checkpoint 时不覆盖（见下方 else 分支）。
            picked = next((d["filename"] for d in dits
                           if d["role"] == "ref2va" and "int4" in d["filename"].lower()), "")
            if not picked:
                picked = next((d["filename"] for d in dits
                               if d["role"] == "ref2va" and "convrot" in d["filename"].lower()), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] == "ref2va"), "")
            if not picked:
                picked = next((d["filename"] for d in dits if d["role"] != "image"), "")
        else:
            picked = next((d["filename"] for d in dits if d["role"] == "image"), "")
            if not picked and dits:
                picked = dits[0]["filename"]
        if not picked and dits:
            picked = dits[0]["filename"]
        final_ckpt = picked
    else:
        final_ckpt = requested_ckpt

    if not final_ckpt:
        raise RuntimeError("未检测到可用的 MiniMax-H3 主模型，请先在顶部『模型管家』下载。")

    # 2. LoRA: ONLY auto-pick when requested_lora is empty or 'auto'; NEVER override explicit 'none' or explicit filename!
    if not requested_lora or requested_lora == "auto":
        ckpt_low = final_ckpt.lower()
        if "image" in ckpt_low:
            final_lora = "none"
        elif "fl2va" in ckpt_low:
            matched = next((l["filename"] for l in loras if l["role"] == "fl2va"), "")
            final_lora = matched or "none"
        else:
            # On Pure T2V without refs, caller passes prefer_role='fl2va'; if only Ref2VA ckpt exists, default to 'none' (25-step)
            if prefer_role == "fl2va":
                final_lora = "none"
            else:
                matched = next((l["filename"] for l in loras if l["role"] == "ref2va"), "")
                final_lora = matched or "none"
    else:
        final_lora = requested_lora

    return final_ckpt, final_lora


def select_quant_and_lora_flags(
    checkpoint: str,
    lora_file: str,
    vram_total_gb: float,
    vram_policy: str,
    steps: int = 0,
    is_video: bool = True,
    loras: list | None = None,
    engine: dict | None = None,
) -> list[str]:
    """构建引擎精度/LoRA 参数。engine（来自工作流预设）显式值优先，否则沿用自动策略。"""
    engine = engine or {}
    flags: list[str] = []
    is_int4 = "int4" in checkpoint.lower()

    q_dit = (engine.get("quant_dit") or "").strip()
    if q_dit and q_dit != "auto":
        flags += ["--quant", f"dit={q_dit}"]
    else:
        if is_int4:
            flags += ["--quant", "dit=int4" if vram_policy == "speed" else "dit=w4a8"]
        else:
            flags += ["--quant", "dit=int8"]

    q_dec = (engine.get("quant_vae_dec") or "").strip()
    if q_dec and q_dec != "auto":
        flags += ["--quant", f"vae-video-dec={q_dec}"]
    else:
        # 8G 以内显卡方向：视频 VAE 解码一律 INT8（TileShare 分块，显存约 1.2 GB）
        flags += ["--quant", "vae-video-dec=int8"]
    q_enc = (engine.get("quant_vae_enc") or "").strip()
    if q_enc and q_enc != "auto":
        flags += ["--quant", f"vae-video-enc={q_enc}"]
    q_txt = (engine.get("quant_text") or "").strip()
    if q_txt and q_txt != "auto":
        flags += ["--quant", f"text={q_txt}"]
    q_attn = (engine.get("quant_attn") or "").strip()
    if q_attn and q_attn != "auto":
        flags += ["--quant", f"attn={q_attn}"]

    vb = (engine.get("vram_budget") or "").strip()
    if vb and vb != "auto":
        flags += ["--vram-budget", vb]
    else:
        flags += compute_vram_budget_flags(vram_total_gb, vram_policy)

    if (engine.get("cuda_graph") or "").strip() not in ("", "auto"):
        flags += ["--cuda-graph", str(engine["cuda_graph"]).strip()]

    if is_video and spark_supported():
        if vram_policy == "speed":
            flags += ["--spark", "on"]
        elif vram_policy == "quality":
            flags += ["--spark", "off"]

    # 多 LoRA：路径:权重:模式（引擎 --lora 可重复）；显式列表优先于单 lora
    if loras:
        for spec in loras:
            p = (spec.get("path") if isinstance(spec, dict) else str(spec)) or ""
            p = str(p).strip()
            if not p or p.lower() == "none":
                continue
            w = spec.get("weight", 1.0) if isinstance(spec, dict) else 1.0
            m = (spec.get("mode", "") if isinstance(spec, dict) else "") or ""
            token = f"{p}:{w}"
            if m and m != "auto":
                token = f"{token}:{m}"
            flags += ["--lora", token]
        lora_low = str((loras[0].get("path") if isinstance(loras[0], dict) else loras[0]) or "").lower()
    else:
        flags += ["--lora", "none"]
        lora_low = (lora_file or "none").lower()
        if lora_file and lora_low != "none":
            suffix = ":1.0:branch" if is_int4 else ":1.0"
            flags += ["--lora", f"{lora_file}{suffix}"]

    # Step & Sampler resolution: 显式 engine 值优先；否则 steps 参数；否则按 LoRA 名自动匹配
    exp_sampler = (engine.get("sampler") or "").strip()
    exp_cfg = (engine.get("cfg") or "").strip()
    exp_shift = (engine.get("shift") or "").strip()
    if exp_sampler and exp_sampler != "auto":
        flags += ["--sampler", exp_sampler]
    if exp_cfg and exp_cfg != "auto":
        flags += ["--cfg", exp_cfg]
    if exp_shift and exp_shift != "auto":
        flags += ["--shift", exp_shift]
    want_steps = steps or (int(engine["steps"]) if str(engine.get("steps", "")).isdigit() else 0)
    already_step = "steps" in [flags[i] for i in range(0, len(flags), 2)] or "--steps" in flags
    if want_steps > 0 and not already_step:
        flags += ["--steps", str(want_steps)]
    elif not want_steps and not already_step:
        if lora_low == "none":
            if "image" not in checkpoint.lower() and not exp_sampler:
                flags += ["--sampler", "euler", "--cfg", "1.0", "--steps", "25"]
        elif "4step" in lora_low:
            flags += ["--steps", "4"]
        elif "8step" in lora_low and not exp_sampler:
            flags += ["--sampler", "euler", "--cfg", "1.0", "--shift", "6/3", "--steps", "8"]

    return flags


def parse_extra_cli_args(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    try:
        return shlex.split(raw.strip(), posix=False)
    except Exception:
        return raw.strip().split()


# ==============================================================================
# Three Generation Pipelines: Image, Video+Audio, and Character Swap
# ==============================================================================
IMAGE_SIZE_MAP = {
    ("9:16", "4mp"): "1728x2368",
    ("9:16", "8mp"): "2432x3328",
    ("9:16", "16mp"): "3456x4672",
    ("2:3", "4mp"): "1632x2464",
    ("2:3", "8mp"): "2304x3456",
    ("2:3", "16mp"): "3264x4896",
    ("3:4", "4mp"): "1728x2304",
    ("3:4", "8mp"): "2432x3264",
    ("3:4", "16mp"): "3456x4608",
    ("4:3", "4mp"): "2304x1728",
    ("4:3", "8mp"): "3264x2464",
    ("4:3", "16mp"): "4608x3456",
    ("3:2", "4mp"): "2464x1632",
    ("3:2", "8mp"): "3456x2304",
    ("3:2", "16mp"): "4896x3264",
    ("16:9", "4mp"): "2560x1440",
    ("16:9", "8mp"): "3840x2176",
    ("16:9", "16mp"): "5120x2880",
    ("21:9", "4mp"): "3040x1312",
    ("21:9", "8mp"): "4320x1856",
    ("21:9", "16mp"): "6112x2624",
    ("1:1", "4mp"): "2048x2048",
    ("1:1", "8mp"): "2816x2816",
    ("1:1", "16mp"): "4096x4096",
}


_TELA_RENDER_HELP_CACHE: str | None = None


def get_tela_render_help() -> str:
    global _TELA_RENDER_HELP_CACHE
    if _TELA_RENDER_HELP_CACHE is not None:
        return _TELA_RENDER_HELP_CACHE
    if not TELA_EXE.is_file():
        return ""
    try:
        proc = subprocess.run(
            [str(TELA_EXE), "render", "--help"],
            cwd=str(BIN_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        _TELA_RENDER_HELP_CACHE = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return _TELA_RENDER_HELP_CACHE
    except Exception:
        return ""


def write_utf8_prompt_file(prefix: str, prompt_text: str) -> Path:
    """Writes prompt as pure UTF-8 (no BOM) file for `tela render --prompt @file.txt`.
    Bypasses Windows C++ char** argv CP936/GBK transcoding corruption on Chinese prompts & multiline text!
    """
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S_%f")
    pfile = OUTPUT_DIR / "cache" / f"{prefix}_{ts}_prompt.txt"
    pfile.write_text(prompt_text.strip(), encoding="utf-8")
    TASKS.log(f"[PROMPT UTF-8] {prompt_text.strip()}")
    return pfile


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_get_tela_render_help = get_tela_render_help
_write_utf8_prompt_file = write_utf8_prompt_file
