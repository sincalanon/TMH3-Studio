# -*- coding: utf-8 -*-
"""engine.progress — split from legacy studio/app.py."""
from __future__ import annotations

import re
from typing import Any

from tmh3_studio.core.paths import ANSI_RE

def parse_run_params(history_lines: list[str]) -> dict[str, Any]:
    """从本次任务的日志行解析真实执行参数：seed / steps / lora。"""
    out: dict[str, Any] = {}
    seed = ""
    steps = ""
    lora = ""
    checkpoint = ""
    for ln in history_lines or []:
        m = re.search(r"--checkpoint\s+(\S+)", ln)
        if m:
            checkpoint = m.group(1)
        m = re.search(r"--seed\s+(-?\d+)", ln)
        if m:
            seed = m.group(1)
        for mm in re.finditer(r"--lora\s+(\S+)", ln):
            v = mm.group(1)
            if v.lower() != "none":
                lora = v
        m = re.search(r"--steps\s+(\d+)", ln)
        if m:
            steps = m.group(1)
        m = re.search(r"done\s+(\d+)\s*/\s*(\d+)", ln)
        if m:
            steps = m.group(2)
    if seed:
        out["seed"] = seed
    if steps:
        out["steps"] = steps
    if lora:
        out["lora"] = lora
    if checkpoint:
        out["checkpoint"] = checkpoint
    return out


# ---------------------------------------------------------------------------
# 引擎进度解析：把 tela 的 HUD / 状态行文本转成 0-99 的数值百分比。
# tela 引擎是 TUI 子进程，进度信息藏在 ANSI HUD 里（阶段名 + 方块进度条、
# "done N/M" 步数、显式 "N%"）。原先只被当成 progress_text 文本展示，
# 任务队列进度条拿不到数值，所以永远显示 0% / 100%。这里统一解析成数值。
# ---------------------------------------------------------------------------
# 阶段 → 其在整条生成流水线中的进度区间（encode → DiT 推理 → decode → 落盘）
_PROGRESS_STAGE_RANGES: dict[str, tuple[int, int]] = {
    "load": (4, 12), "loading": (4, 12), "model": (4, 12), "calibrate": (4, 12),
    "encode": (12, 34), "text": (12, 34), "prompt": (12, 34),
    "dit": (34, 70), "compute": (34, 70), "denoise": (34, 70),
    "step": (34, 70), "steps": (34, 70), "sampling": (34, 70),
    "decode": (70, 96), "vae": (70, 96),
    "save": (96, 99), "saved": (96, 99), "done": (96, 99),
}
_PROGRESS_STEP_RE = re.compile(r"\b(?:done|step|steps|iter|iteration)\s+(\d+)\s*/\s*(\d+)\b", re.I)
_PROGRESS_PCT_RE = re.compile(r"\b(\d{1,3})\s*%")
_PROGRESS_BLOCK_RE = re.compile(r"[█▓▒░]+")
_PROGRESS_BLOCK_WEIGHT = {"█": 1.0, "▓": 0.7, "▒": 0.4, "░": 0.0}


def parse_tela_progress(text: str) -> tuple[int, str]:
    """解析 tela 引擎的一行输出，返回 (0-99 百分比, 阶段名)。无有效信号返回 (0, '')。

    信号优先级（可靠性从高到低）：
      1. "done 1/2" / "step 3/8" 步数 → 映射到 DiT 推理区间
      2. 阶段名 + 方块进度条（"decode █████▓▒░"）→ 映射到该阶段区间
      3. 显式百分比（"68%"）
      4. 仅阶段名（"encode..."）→ 取该阶段起点，保证进度不卡在 0
    """
    if not text:
        return 0, ""
    plain = ANSI_RE.sub("", text).replace("▀", "").strip()
    if not plain:
        return 0, ""
    low = plain.lower()

    # 1) 步数最可靠：done 1/2 → DiT 区间中点
    m = _PROGRESS_STEP_RE.search(plain)
    if m:
        cur, tot = int(m.group(1)), int(m.group(2))
        if tot > 0:
            lo, hi = _PROGRESS_STAGE_RANGES["dit"]
            return max(0, min(99, int(lo + min(1.0, cur / tot) * (hi - lo)))), "推理"

    # 2) 阶段 + 方块进度条（真实进度条至少 8 格，排除标题里的装饰性 "░▒▓█"）
    block = _PROGRESS_BLOCK_RE.search(plain)
    if block and len(block.group(0)) >= 8:
        chars = block.group(0)
        filled = sum(_PROGRESS_BLOCK_WEIGHT.get(c, 0.0) for c in chars) / len(chars)
        stage = next((s for s in _PROGRESS_STAGE_RANGES if re.search(rf"\b{s}\b", low)), "")
        if stage:
            lo, hi = _PROGRESS_STAGE_RANGES[stage]
            return max(0, min(99, int(lo + filled * (hi - lo)))), stage
        return max(0, min(99, int(filled * 100))), ""

    # 3) 显式百分比
    m = _PROGRESS_PCT_RE.search(plain)
    if m:
        return max(0, min(99, int(m.group(1)))), ""

    # 4) 仅阶段名 → 阶段起点
    stage = next((s for s in _PROGRESS_STAGE_RANGES if re.search(rf"\b{s}\b", low)), "")
    if stage:
        return _PROGRESS_STAGE_RANGES[stage][0], stage
    return 0, ""


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_parse_run_params = parse_run_params
_parse_tela_progress = parse_tela_progress
