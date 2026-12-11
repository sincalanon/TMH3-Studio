# -*- coding: utf-8 -*-
"""engine.accel — 可选采样加速方案（目前：NVIDIA AnyFlow 2.0 四步）。

AnyFlow 2.0（tela v0.5.6+，PR #154）：Apache-2.0 的 4 步连续时域蒸馏 LoRA，
Ref2VA 与 T2VA 各一个（sfumato-ai/AnyFlow2-H3-safetensors）。tela 官方 preset
（native/presets/anyflow2-*.txt）的参数是：
    lora=<file>:1.0:fold  sampler=euler  cfg=1.0  shift=12/3  steps=4  spark=on
我们不直接用 `--preset`（anyflow2-ref2va 会把主模型钉死成 Singularity v1.3），
而是把同样的参数拼进命令，保留用户/自动选择的主模型。INT8/BF16 主模型用 :fold
（零额外计算），INT4/NVFP4 主模型必须用 :branch。步数支持 4 / 6 / 8。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tmh3_studio.engine.version import ANYFLOW2_MIN_TELA, RECOMMENDED_TELA, TelaCapabilities

ANYFLOW2_LORAS = {
    "ref2va": "anyflow2_h3_ref2va_33b_4step_bf16.safetensors",
    "t2va": "anyflow2_h3_t2va_33b_4step_bf16.safetensors",
}
ANYFLOW2_STEPS = (4, 6, 8)
ACCEL_MODES = ("auto", "anyflow2")


@dataclass
class AccelPlan:
    loras: list[dict] = field(default_factory=list)
    engine: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    lora_file: str = ""


def anyflow2_role(prefer_role: str) -> str:
    """视频页角色 → AnyFlow LoRA：纯文生 / 首尾帧(FL2VA 主模型) 用 t2va，其余用 ref2va。"""
    return "t2va" if prefer_role == "fl2va" else "ref2va"


def find_anyflow2_lora(models_dir: str, role: str) -> Path | None:
    name = ANYFLOW2_LORAS[role]
    for sub in ("loras", "lora", ""):
        p = Path(models_dir) / sub / name if sub else Path(models_dir) / name
        if p.is_file():
            return p
    return None


def plan_anyflow2(models_dir: str, checkpoint: str, prefer_role: str, caps: TelaCapabilities,
                  steps: int = 0, engine: dict | None = None) -> AccelPlan:
    if not caps.anyflow2:
        raise RuntimeError(
            f"AnyFlow 2.0 四步加速需要 tela ≥ {ANYFLOW2_MIN_TELA}，当前为 {caps.version or '未知版本'}；"
            f"请先升级到推荐版本 {RECOMMENDED_TELA}。"
        )
    role = anyflow2_role(prefer_role)
    lora = find_anyflow2_lora(models_dir, role)
    if lora is None:
        raise RuntimeError(
            f"未找到 AnyFlow 2.0 加速 LoRA「{ANYFLOW2_LORAS[role]}」。请在『模型管家』下载"
            f"「AnyFlow 2.0 四步加速 LoRA（{'参考/图生' if role == 'ref2va' else '文生/首尾帧'}）」后重试。"
        )
    plan = AccelPlan(lora_file=lora.name)
    low = (checkpoint or "").lower()
    mode = "branch" if ("int4" in low or "nvfp4" in low) else "fold"
    if mode == "branch" and caps.branch_lora_crash:
        plan.warnings.append(f"tela {caps.version} 的 :branch LoRA 存在崩溃问题（#187），建议升级到 {RECOMMENDED_TELA}")
    plan.loras = [{"path": lora.name, "weight": 1.0, "mode": mode}]
    want = steps if steps in ANYFLOW2_STEPS else 4
    if steps and steps not in ANYFLOW2_STEPS:
        plan.warnings.append(f"AnyFlow 2.0 只支持 4 / 6 / 8 步，已把 {steps} 步改为 4 步")
    eng = dict(engine or {})
    eng.update({"sampler": "euler", "cfg": "1.0", "shift": "12/3", "steps": str(want)})
    plan.engine = eng
    return plan
