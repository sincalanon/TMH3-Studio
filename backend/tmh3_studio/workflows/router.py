# -*- coding: utf-8 -*-
"""workflows.router — split from legacy studio/app.py."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from tmh3_studio.core.config import load_workflows, save_workflows
from tmh3_studio.workflows.schemas import WorkflowDeleteReq, WorkflowResolveReq, WorkflowSaveReq
from tmh3_studio.workflows.service import _workflow_resolve_payload
from fastapi import APIRouter
from tmh3_studio.responses import WorkflowsResponse

router = APIRouter()

@router.get("/api/workflows", response_model=WorkflowsResponse, response_model_exclude_unset=True)
def api_workflows_list() -> dict[str, Any]:
    return load_workflows()


@router.post("/api/workflows/save")
def api_workflows_save(req: WorkflowSaveReq) -> dict[str, Any]:
    if not req.name.strip():
        raise HTTPException(status_code=400, detail="工作流名不能为空")
    data = load_workflows()
    data.setdefault("workflows", {})[req.name.strip()] = req.config
    save_workflows(data)
    return {"ok": True, "name": req.name.strip(), "workflows": data}


@router.post("/api/workflows/delete")
def api_workflows_delete(req: WorkflowDeleteReq) -> dict[str, Any]:
    data = load_workflows()
    if req.name in data.get("workflows", {}):
        del data["workflows"][req.name]
        save_workflows(data)
    return {"ok": True, "name": req.name, "workflows": data}


@router.post("/api/workflows/resolve")
def api_workflows_resolve(req: WorkflowResolveReq) -> dict[str, Any]:
    payload = _workflow_resolve_payload(req.name, req.base)
    kind = str(payload.get("kind") or "").lower()
    if not kind:
        wf = load_workflows().get("workflows", {}).get(req.name, {})
        kind = str(wf.get("kind") or "video").lower()
    valid = {"image": "/api/generate/image", "video": "/api/generate/video", "swap": "/api/generate/swap"}
    endpoint = valid.get(kind, "/api/generate/video")
    return {"ok": True, "name": req.name, "kind": kind, "endpoint": endpoint, "payload": payload}
