# -*- coding: utf-8 -*-
"""workflows.router — split from legacy studio/app.py."""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException
from tmh3_studio.core.config import load_workflows, save_workflows
from tmh3_studio.workflows.schemas import WorkflowDeleteReq, WorkflowResolveReq, WorkflowSaveReq
from tmh3_studio.workflows.service import workflow_resolve_payload
from fastapi import APIRouter
from tmh3_studio.responses import WorkflowsResponse

router = APIRouter()

MCP_NAME_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")

@router.get("/api/workflows", response_model=WorkflowsResponse, response_model_exclude_unset=True)
def api_workflows_list() -> dict[str, Any]:
    return load_workflows()


@router.post("/api/workflows/save")
def api_workflows_save(req: WorkflowSaveReq) -> dict[str, Any]:
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="工作流名不能为空")
    data = load_workflows()
    wfs = data.setdefault("workflows", {})
    # 新方案的名字就是 MCP 调用名（tela_workflow_run(name=...)），只许英文/数字/下划线/短横线；
    # 已存在的旧名字照旧可以覆盖保存，不让历史数据存不了
    if name not in wfs and not MCP_NAME_RE.fullmatch(name):
        raise HTTPException(status_code=400, detail="MCP 调用名只能用英文字母、数字、下划线、短横线，例如 pika-2step")
    kind = str((req.config or {}).get("kind") or "video").lower()
    if kind not in ("image", "video", "swap"):
        raise HTTPException(status_code=400, detail=f"方案类型不对：{kind}（只支持 image / video / swap）")
    wfs[name] = req.config
    save_workflows(data)
    return {"ok": True, "name": name, "workflows": data}


@router.post("/api/workflows/delete")
def api_workflows_delete(req: WorkflowDeleteReq) -> dict[str, Any]:
    data = load_workflows()
    if req.name in data.get("workflows", {}):
        del data["workflows"][req.name]
        save_workflows(data)
    return {"ok": True, "name": req.name, "workflows": data}


@router.post("/api/workflows/resolve")
def api_workflows_resolve(req: WorkflowResolveReq) -> dict[str, Any]:
    payload = workflow_resolve_payload(req.name, req.base)
    kind = str(payload.get("kind") or "").lower()
    if not kind:
        wf = load_workflows().get("workflows", {}).get(req.name, {})
        kind = str(wf.get("kind") or "video").lower()
    valid = {"image": "/api/generate/image", "video": "/api/generate/video", "swap": "/api/generate/swap"}
    endpoint = valid.get(kind, "/api/generate/video")
    return {"ok": True, "name": req.name, "kind": kind, "endpoint": endpoint, "payload": payload}
