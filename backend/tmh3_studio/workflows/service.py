# -*- coding: utf-8 -*-
"""workflows.service — split from legacy studio/app.py."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from tmh3_studio.core.config import load_workflows
from tmh3_studio.tasks.manager import TASKS

def workflow_resolve_payload(name: str, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """按名字把工作流预设展开成生成请求 payload。优先级：base(显式) > 预设 defaults > 引擎参数 > 自动。"""
    data = load_workflows()
    wf = data.get("workflows", {}).get(name)
    if not isinstance(wf, dict):
        raise HTTPException(status_code=404, detail=f"工作流不存在: {name}")
    base = dict(base or {})
    payload: dict[str, Any] = {}
    ckpt = wf.get("checkpoint") or "auto"
    loras = wf.get("loras") or []
    payload["checkpoint"] = base.pop("checkpoint", ckpt)
    if loras:
        payload["loras"] = base.pop("loras", loras)
    else:
        payload["lora"] = base.pop("lora", None) or wf.get("lora") or "auto"
    engine = dict(wf.get("engine") or {})
    if base.get("engine"):
        engine.update(base.pop("engine") or {})
    if engine:
        payload["engine"] = engine
    defaults = dict(wf.get("defaults") or {})
    for k, v in defaults.items():
        payload[k] = v
    # base 剩余字段（prompt / refs / steps / seed / seconds / overrides 等）显式覆盖
    for k, v in base.items():
        if k in ("overrides",):
            continue
        payload[k] = v
    ov = base.get("overrides") or {}
    if isinstance(ov, dict):
        for k, v in ov.items():
            payload[k] = v
    payload.pop("engine", None) if not payload.get("engine") else None
    return payload


def apply_workflow_to_req(req) -> None:
    """若请求带 workflow 名，用预设展开覆盖 req 字段（显式字段优先）。"""
    name = getattr(req, "workflow", "") or ""
    if not name:
        return
    wf = load_workflows().get("workflows", {}).get(name)
    if not isinstance(wf, dict):
        raise HTTPException(status_code=404, detail=f"工作流不存在: {name}")
    engine = dict(wf.get("engine") or {})
    if engine:
        req.engine = engine
    if wf.get("checkpoint") and req.checkpoint in ("auto", "", None):
        req.checkpoint = wf["checkpoint"]
    if wf.get("loras") and not req.loras:
        req.loras = wf["loras"]
    elif wf.get("lora") and req.lora in ("auto", "none", "", None):
        req.lora = wf["lora"]
    given = req.model_fields_set if hasattr(req, "model_fields_set") else set()
    for k, v in (wf.get("defaults") or {}).items():
        if k not in given and hasattr(req, k):
            setattr(req, k, v)
    TASKS.log(f"🔧 应用工作流预设「{name}」：主模型={req.checkpoint} LoRA数={len(req.loras)} 引擎参数={engine}")


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_apply_workflow_to_req = apply_workflow_to_req
_workflow_resolve_payload = workflow_resolve_payload
