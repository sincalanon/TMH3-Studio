"""端到端：设置模型目录 → 提交生图 → 队列执行假 tela → 作品落盘 → 历史任务可见。"""
import os
import time
from pathlib import Path


def _wait_idle(client, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("任务超时未结束")


def test_image_generation_through_queue(client):
    root = Path(os.environ["TELA_STUDIO_ROOT"])
    r = client.post("/api/settings", json={"models_dir": str(root / "models")})
    assert r.status_code == 200, r.text

    r = client.post("/api/generate/image", json={
        "prompt": "一只橘猫坐在窗台上", "checkpoint": "fake_image.safetensors", "lora": "none", "seed": 42,
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    result = st["last_result"]
    assert result["kind"] == "image"
    assert (root / "outputs" / "images" / result["name"]).is_file()
    assert str(result.get("seed")) == "42"

    items = client.get("/api/batch/list").json()
    flat = [it for b in items.get("batches", items.get("items", [])) for it in (b.get("items", [b]) if isinstance(b, dict) else [])]
    assert any(it.get("status") == "done" for it in flat) or "done" in str(items)
