"""tela 版本适配：0.4.x / 0.5.x 版本探测、能力表、多段参考视频参数，以及假 tela 端到端视频生成。"""
import json
import os
import time
from pathlib import Path

import pytest

from tmh3_studio.engine import version as tv
from tmh3_studio.engine.refs import build_multiref, normalize_mp

ROOT = Path(os.environ["TMH3_STUDIO_ROOT"])
BIN = ROOT / "bin"


def _set_fake_version(v: str) -> None:
    (BIN / "fake_version.txt").write_text(v, encoding="utf-8")
    tv.reset_cache()


@pytest.fixture(autouse=True)
def _restore_version():
    yield
    _set_fake_version("0.5.1")


@pytest.mark.parametrize(
    "text,ver,abi",
    [
        ("sfumato tela 0.5.1 (abi v4)", "0.5.1", 4),
        ("sfumato tela 0.4.37 (abi v3)\n", "0.4.37", 3),
        ("tela 0.4.37", "0.4.37", None),
        ("garbage", "", None),
    ],
)
def test_parse_version_output(text, ver, abi):
    v = tv.parse_version_output(text)
    assert v.version == ver and v.abi == abi


@pytest.mark.parametrize(
    "fake,abi,multi,motion_fix,max_videos",
    [("0.5.1", 4, True, True, 16), ("0.4.37", 3, True, False, 16), ("0.4.30", 3, False, False, 1)],
)
def test_detect_and_capabilities(fake, abi, multi, motion_fix, max_videos):
    _set_fake_version(fake)
    v = tv.detect_tela_version()
    assert (v.version, v.abi, v.source) == (fake, abi, "cli")
    caps = tv.capabilities(v)
    assert caps.multi_ref_video is multi
    assert caps.codec_motion_fix is motion_fix
    assert caps.max_ref_videos == max_videos
    assert caps.spark is True  # --spark 在 0.4.x 与 0.5.x 都存在


def test_spark_not_disabled_on_05():
    from tmh3_studio.updates.service import _spark_supported

    _set_fake_version("0.5.8")
    assert _spark_supported() is True


def test_normalize_mp():
    assert normalize_mp("0.23") == "0.23mp"
    assert normalize_mp("0.5MP") == "0.5mp"
    assert normalize_mp("auto") == "" and normalize_mp("") == "" and normalize_mp("bad") == ""


def test_build_multiref_order_and_tags():
    caps = tv.capabilities(tv.TelaVersion("0.5.1", 4, "cli"))
    items = ["/u/sheet.png", "/u/motion.mp4", "/u/scene.mov", "/u/voice.wav"]
    plan = build_multiref(items, ["", "", "0.23", ""], caps)
    assert plan.args == [
        "--ref", "/u/sheet.png:0.92mp",
        "--ref", "/u/motion.mp4",
        "--ref", "/u/scene.mov:0.23mp",
        "--ref", "/u/voice.wav",
    ]
    assert plan.tags == ["<Picture 1>", "<Video 1>", "<Video 2>", "<Audio 1>"]
    assert plan.n_videos == 2 and not plan.warnings


def test_build_multiref_old_tela_keeps_first_video():
    caps = tv.capabilities(tv.TelaVersion("0.4.30", 3, "cli"))
    plan = build_multiref(["/u/a.mp4", "/u/b.mp4", "/u/c.mp4"], [], caps)
    assert plan.args == ["--ref", "/u/a.mp4"]
    assert plan.dropped == ["/u/b.mp4", "/u/c.mp4"]
    assert any("不支持多段参考视频" in w for w in plan.warnings)


def test_build_multiref_caps_at_16_videos():
    caps = tv.capabilities(tv.TelaVersion("0.5.1", 4, "cli"))
    plan = build_multiref([f"/u/v{i}.mp4" for i in range(20)], [], caps)
    assert plan.n_videos == 16 and len(plan.dropped) == 4


def test_engine_version_endpoint(client):
    _set_fake_version("0.5.1")
    r = client.get("/api/engine/version", params={"refresh": True})
    assert r.status_code == 200
    body = r.json()
    assert body["version"] == "0.5.1" and body["abi"] == 4 and body["multi_ref_video"] is True


def _wait_idle(client, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("任务超时未结束")


@pytest.mark.parametrize("fake", ["0.5.1", "0.4.37"])
def test_video_multiref_e2e(client, fake):
    """上传 1 图 + 3 段视频（排序后）→ /api/generate/video → 假 tela 收到按顺序的 --ref。"""
    _set_fake_version(fake)
    client.post("/api/settings", json={"models_dir": str(ROOT / "models")})
    paths = []
    for name in ["hero.png", "dance.mp4", "camera.mp4", "crowd.mp4"]:
        r = client.post("/api/upload", files={"file": (name, b"0" * 32, "application/octet-stream")})
        assert r.status_code == 200, r.text
        paths.append(r.json()["path"])
    order = [paths[0], paths[2], paths[1], paths[3]]  # 用户把 camera 拖到 dance 前面
    r = client.post("/api/generate/video", json={
        "prompt": "<Picture 1> dances like <Video 1> while the camera follows <Video 2>, crowd from <Video 3>.",
        "checkpoint": "minimax-h3-ref2va-int4.safetensors", "lora": "none",
        "video_submode": "multiref", "ref_items": order, "ref_items_mp": ["", "0.23", "", "0.5"],
        "size": "640x352", "seconds": 3, "audio_mode": "generate", "seed": 7,
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    assert st["last_result"]["kind"] == "video"
    rec = json.loads((BIN / "last_render.json").read_text())
    assert rec["version"] == fake
    assert rec["refs"] == [f"{order[0]}:0.92mp", f"{order[1]}:0.23mp", order[2], f"{order[3]}:0.5mp"]
