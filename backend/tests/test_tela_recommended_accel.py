"""tela 推荐版本（0.5.22）+ AnyFlow 2.0 四步加速（v0.5.6+）+ RelayVSR 超分（v0.5.19+ / 4× v0.5.20+）。"""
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
    "ver,upgrade,spill,branch_crash,anyflow,up2,up4",
    [
        ("0.5.1", True, False, False, False, False, False),
        ("0.5.6", True, False, False, True, False, False),
        ("0.5.9", True, True, False, True, False, False),
        ("0.5.17", True, True, True, True, False, False),
        ("0.5.18", True, False, False, True, False, False),
        ("0.5.19", True, False, False, True, True, False),
        ("0.5.20", True, False, False, True, True, True),
        ("0.5.22", False, False, False, True, True, True),
    ],
)
def test_capabilities_recommended(ver, upgrade, spill, branch_crash, anyflow, up2, up4):
    caps = tv.capabilities(tv.TelaVersion(ver, 4, "cli"))
    assert caps.recommended == "0.5.22"
    assert caps.upscaler is up2 and caps.upscaler_x4 is up4
    assert caps.win_acp_1113 is (not up4)
    assert caps.upgrade_recommended is upgrade
    assert caps.text_spill_regression is spill
    assert caps.branch_lora_crash is branch_crash
    assert caps.anyflow2 is anyflow
    if spill:
        assert any("32GB" in n for n in caps.notes)


def test_annotate_recommended():
    from tmh3_studio.updates.service import _annotate_tela_recommended

    it = _annotate_tela_recommended({"current": "0.5.20", "latest": "0.5.22", "status": "latest", "message": ""})
    assert it["below_recommended"] and "0.5.22" in it["message"] and it["status"] == "update"
    it = _annotate_tela_recommended({"current": "0.5.22", "latest": "0.5.23", "status": "update", "message": "发现新版本 v0.5.23"})
    assert not it["below_recommended"] and it["message"] == "发现新版本 v0.5.23"


def test_plan_anyflow2(tmp_path):
    (tmp_path / "loras").mkdir()
    (tmp_path / "loras" / ANYFLOW2_LORAS["ref2va"]).write_bytes(b"0")
    caps = tv.capabilities(tv.TelaVersion("0.5.20", 4, "cli"))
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
    _set_fake_version("0.5.20")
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


def test_upscaler_flags(tmp_path):
    from tmh3_studio.engine.upscale import available_upscales, upscaler_flags

    caps20 = tv.capabilities(tv.TelaVersion("0.5.20", 4, "cli"))
    caps19 = tv.capabilities(tv.TelaVersion("0.5.19", 4, "cli"))
    caps18 = tv.capabilities(tv.TelaVersion("0.5.18", 4, "cli"))
    assert upscaler_flags(str(tmp_path), "off", caps18) == []
    with pytest.raises(RuntimeError, match="0.5.19"):
        upscaler_flags(str(tmp_path), "x2", caps18)
    with pytest.raises(RuntimeError, match="0.5.20"):
        upscaler_flags(str(tmp_path), "x4", caps19)
    with pytest.raises(RuntimeError, match="模型管家"):
        upscaler_flags(str(tmp_path), "x4", caps20)
    (tmp_path / "upscale_models").mkdir()
    (tmp_path / "vae").mkdir()
    (tmp_path / "upscale_models" / "relayvsr_x4_int8_convrot.safetensors").write_bytes(b"0")
    with pytest.raises(RuntimeError, match="Flash VAE"):
        upscaler_flags(str(tmp_path), "x4", caps20)
    (tmp_path / "vae" / "relayvsr_flash_vae_x4_fp32.safetensors").write_bytes(b"0")
    assert upscaler_flags(str(tmp_path), "x4", caps20) == ["--upscaler", "relayvsr-x4"]
    assert available_upscales(str(tmp_path)) == ["x4"]


def test_video_upscale_x4_e2e(client):
    _set_fake_version("0.5.20")
    models = ROOT / "models"
    for sub, name in [("upscale_models", "relayvsr_x4_int8_convrot.safetensors"),
                      ("vae", "relayvsr_flash_vae_x4_fp32.safetensors")]:
        (models / sub).mkdir(parents=True, exist_ok=True)
        (models / sub / name).write_bytes(b"0")
    client.post("/api/settings", json={"models_dir": str(models)})
    r = client.post("/api/generate/video", json={
        "prompt": "A lighthouse at dusk, waves rolling in, slow push-in.",
        "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "lora": "none",
        "video_submode": "standard", "size": "640x352", "seconds": 3, "audio_mode": "generate",
        "seed": 3, "upscale": "x4",
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = json.loads((BIN / "last_render.json").read_text())["argv"]
    assert argv[argv.index("--upscaler") + 1] == "relayvsr-x4"
