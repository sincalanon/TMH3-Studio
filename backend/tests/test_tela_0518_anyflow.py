"""tela 0.5.18 推荐版本 + AnyFlow 2.0 四步加速（v0.5.6+）。"""
import json
import os
import time
from pathlib import Path

import pytest

from tmh3_studio.engine import version as tv
from tmh3_studio.engine.accel import ANYFLOW2_LORAS, plan_anyflow2

ROOT = Path(os.environ["TMH3_STUDIO_ROOT"])
BIN = ROOT / "bin"


def _set_fake_version(v: str) -> None:
    (BIN / "fake_version.txt").write_text(v, encoding="utf-8")
    tv.reset_cache()


@pytest.fixture(autouse=True)
def _restore():
    yield
    _set_fake_version("0.5.1")


@pytest.mark.parametrize(
    "ver,upgrade,spill,branch_crash,anyflow",
    [
        ("0.5.1", True, False, False, False),
        ("0.5.6", True, False, False, True),
        ("0.5.9", True, True, False, True),
        ("0.5.17", True, True, True, True),
        ("0.5.18", False, False, False, True),
        ("0.5.19", False, False, False, True),
    ],
)
def test_capabilities_recommended(ver, upgrade, spill, branch_crash, anyflow):
    caps = tv.capabilities(tv.TelaVersion(ver, 4, "cli"))
    assert caps.recommended == "0.5.18"
    assert caps.upgrade_recommended is upgrade
    assert caps.text_spill_regression is spill
    assert caps.branch_lora_crash is branch_crash
    assert caps.anyflow2 is anyflow
    if spill:
        assert any("32GB" in n for n in caps.notes)


def test_annotate_recommended():
    from tmh3_studio.updates.service import _annotate_tela_recommended

    it = _annotate_tela_recommended({"current": "0.5.12", "latest": "0.5.19", "status": "update", "message": ""})
    assert it["below_recommended"] and "0.5.18" in it["message"]
    it = _annotate_tela_recommended({"current": "0.5.18", "latest": "0.5.19", "status": "update", "message": "发现新版本 v0.5.19"})
    assert not it["below_recommended"] and it["message"] == "发现新版本 v0.5.19"


def test_plan_anyflow2(tmp_path):
    (tmp_path / "loras").mkdir()
    (tmp_path / "loras" / ANYFLOW2_LORAS["ref2va"]).write_bytes(b"0")
    caps = tv.capabilities(tv.TelaVersion("0.5.18", 4, "cli"))
    p = plan_anyflow2(str(tmp_path), "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "ref2va", caps)
    assert p.loras == [{"path": ANYFLOW2_LORAS["ref2va"], "weight": 1.0, "mode": "fold"}]
    assert p.engine == {"sampler": "euler", "cfg": "1.0", "shift": "12/3", "steps": "4"}
    p = plan_anyflow2(str(tmp_path), "minimax-h3-ref2va-int4.safetensors", "ref2va", caps, steps=7)
    assert p.loras[0]["mode"] == "branch" and p.engine["steps"] == "4" and p.warnings
    with pytest.raises(RuntimeError, match="t2va"):
        plan_anyflow2(str(tmp_path), "x_fl2va_int8.safetensors", "fl2va", caps)
    with pytest.raises(RuntimeError, match="0.5.6"):
        plan_anyflow2(str(tmp_path), "x.safetensors", "ref2va", tv.capabilities(tv.TelaVersion("0.5.1", 4, "cli")))


def _wait_idle(client, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("任务超时未结束")


def test_video_anyflow2_e2e(client):
    _set_fake_version("0.5.18")
    models = ROOT / "models"
    (models / "loras").mkdir(parents=True, exist_ok=True)
    (models / "loras" / ANYFLOW2_LORAS["t2va"]).write_bytes(b"0")
    client.post("/api/settings", json={"models_dir": str(models)})
    r = client.post("/api/generate/video", json={
        "prompt": "A lighthouse at dusk, waves rolling in, slow push-in.",
        "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "lora": "none",
        "video_submode": "standard", "size": "640x352", "seconds": 3, "audio_mode": "generate",
        "seed": 3, "accel": "anyflow2",
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = json.loads((BIN / "last_render.json").read_text())["argv"]
    joined = " ".join(argv)
    assert f"--lora {ANYFLOW2_LORAS['t2va']}:1.0:fold" in joined
    assert "--sampler euler" in joined and "--cfg 1.0" in joined and "--shift 12/3" in joined
    assert argv[argv.index("--steps") + 1] == "4" and argv.count("--steps") == 1
    assert "--lora none" not in joined
