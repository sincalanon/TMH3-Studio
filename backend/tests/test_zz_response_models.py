"""Phase 1b：高频接口加了 response_model 之后，返回的 JSON 必须与 handler 原始 dict 完全一致
（字段不丢、不多、类型不变），旧前端 / MCP 才能无感升级。文件名以 zz 开头，放在其它端到端测试之后跑，
这样队列、批次、作品库里都有真实数据。"""
import json
import time

import pytest

from tmh3_studio.library import router as lib_router
from tmh3_studio.system import router as sys_router
from tmh3_studio.tasks import router as task_router
from tmh3_studio.workflows import router as wf_router


def _wait_batch(client, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/batch/status").json()
        if st["items"] and all(i["status"] in ("done", "failed", "cancelled") for i in st["items"]):
            return st
        time.sleep(0.1)
    raise AssertionError("batch did not finish")


@pytest.fixture(scope="module", autouse=True)
def _data(client):
    # 一个两项批次：一项成功（图片）、一项会失败（缺工作流），让 error / result 两种分支都有数据
    client.post("/api/settings", json={"models_dir": ""})
    client.post("/api/batch/submit", json={"jobs": [
        {"label": "图", "workflow": "demo", "kind": "image", "prompt": "a cat"},
        {"label": "坏", "workflow": "no_such_workflow", "kind": "video", "prompt": "x"},
    ]})
    _wait_batch(client)
    # 再单独跑一次生图，让 /api/task 的 last_result（GenResult）有真实数据
    import os
    client.post("/api/settings", json={"models_dir": os.path.join(os.environ["TMH3_STUDIO_ROOT"], "models")})
    client.post("/api/generate/image", json={"prompt": "a dog", "checkpoint": "fake_image.safetensors", "lora": "none"})
    end = time.time() + 20
    while client.get("/api/task").json()["running"] and time.time() < end:
        time.sleep(0.1)
    assert client.get("/api/task").json()["last_result"]["kind"] == "image"


def _same(raw, got):
    assert json.loads(json.dumps(raw)) == got


@pytest.mark.parametrize("path,fn", [
    ("/api/task", lambda: task_router.api_task_state()),
    ("/api/batch/status", lambda: task_router.api_batch_status()),
    ("/api/batch/list", lambda: task_router.api_batch_list()),
    ("/api/library", lambda: lib_router.api_library()),
    ("/api/gallery", lambda: lib_router.api_gallery()),
    ("/api/workflows", lambda: wf_router.api_workflows_list()),
    ("/api/engine/version", lambda: sys_router.api_engine_version()),
])
def test_response_model_is_lossless(client, path, fn):
    got = client.get(path).json()
    _same(fn(), got)


def test_status_lossless(client):
    got = client.get("/api/status").json()
    raw = sys_router.api_status()
    raw["task"] = got["task"]  # 两次调用之间任务状态不会变，这里只防时间戳类字段抖动
    _same(raw, got)
    assert "catalog" in got["models"] and "drives" in got["env"]


def test_batch_has_both_branches(client):
    rows = client.get("/api/batch/list").json()["batches"]
    assert any(r["done"] >= 1 and r["failed"] >= 1 for r in rows)  # 成功 + 失败两种分支都走过了校验


def test_performance_shape(client):
    got = client.get("/api/performance").json()
    assert set(got) >= {"cpu", "memory", "vram", "time", "cached"}


def test_openapi_has_response_schemas(client):
    spec = client.get("/openapi.json").json()
    schemas = spec["components"]["schemas"]
    for name in ("StatusResponse", "TaskState", "BatchState", "BatchListResponse", "LibraryPage",
                 "GalleryResponse", "WorkflowsResponse", "PerformanceResponse", "EngineCapabilities"):
        assert name in schemas, name
    ok = spec["paths"]["/api/task"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert ok["$ref"].endswith("/TaskState")



def test_batch_ids_unique_within_same_second():
    from tmh3_studio.tasks.manager import TASKS
    a = TASKS._new_batch_id()
    TASKS.batch_history[a] = {"batch_id": a, "items": []}
    try:
        b = TASKS._new_batch_id()
        assert b != a and b.startswith(a.split("-")[0])
    finally:
        TASKS.batch_history.pop(a, None)
