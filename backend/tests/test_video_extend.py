"""视频续写（tela ≥ 0.5.21 的 --extend）：网格换算、版本门槛、假 tela 端到端（含 FFmpeg 截尾 + 拼接）。"""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tmh3_studio.engine import extend as ex
from tmh3_studio.engine import version as tv

ROOT = Path(os.environ["TMH3_STUDIO_ROOT"])
BIN = ROOT / "bin"
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _set_fake_version(v: str) -> None:
    (BIN / "fake_version.txt").write_text(v, encoding="utf-8")
    tv.reset_cache()


@pytest.fixture(autouse=True)
def _restore():
    yield
    _set_fake_version("0.5.1")


def _wait_idle(client, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("任务超时未结束")


def _probe(p: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
                         capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    return {"w": v["width"], "h": v["height"], "dur": float(d["format"]["duration"]),
            "audio": any(s["codec_type"] == "audio" for s in d["streams"])}


def _make_source(name: str, seconds: float, audio: bool = True, size: str = "640x352", rate: int = 30) -> Path:
    out = ROOT / "outputs" / "videos" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}", "-t", str(seconds)]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", str(seconds), "-c:a", "aac"]
    subprocess.run(cmd + ["-pix_fmt", "yuv420p", "-c:v", "libx264", str(out)], check=True)
    return out


def test_grid_math():
    assert ex.is_valid_anchor(39, True) and ex.is_valid_anchor(90, True) and not ex.is_valid_anchor(56, True)
    assert ex.is_valid_anchor(22, False) and not ex.is_valid_anchor(30, False)
    assert ex.snap_anchor(0, True, 500) == 39
    assert ex.snap_anchor(100, True, 500) == 90
    assert ex.snap_anchor(141, True, 120) == 90  # 原视频只有 120 帧
    assert ex.snap_anchor(30, False, 500) == 22
    assert ex.snap_anchor(0, True, 30) == 0  # 太短
    assert ex.total_frames(39, 5) == 39 + 119
    assert ex.total_frames(39, 1) == 39 + ex.MIN_NEW_FRAMES
    assert ex.total_frames(141, 60) <= ex.MAX_TOTAL_FRAMES
    assert (ex.total_frames(39, 7) - 5) % 17 == 0


def test_resolve_source():
    assert ex.resolve_extend_source("/outputs/videos/a.mp4?t=1") == str(ROOT / "outputs" / "videos" / "a.mp4")
    assert ex.resolve_extend_source("/abs/x.mp4") == "/abs/x.mp4"
    for bad in ("/outputs/images/a.png", "/outputs/videos/../x.mp4", "/outputs/a/b/c.mp4"):
        with pytest.raises(ValueError):
            ex.resolve_extend_source(bad)


@pytest.mark.parametrize("ver,ok", [("0.5.20", False), ("0.5.21", True), ("0.6.0", True)])
def test_capability_gate(ver, ok):
    caps = tv.capabilities(tv.TelaVersion(ver, 5, "cli"))
    assert caps.extend is ok
    assert caps.recommended == "0.5.22"  # 0.5.22 修了 #385，推荐版本可直接用续写
    assert caps.oneshot_text_resident is (ver == "0.5.21")
    assert caps.upgrade_recommended is (ver != "0.6.0")
    if ver == "0.5.21":
        assert any("#385" in n for n in caps.notes)


def test_engine_version_endpoint_exposes_extend(client):
    _set_fake_version("0.5.21")
    j = client.get("/api/engine/version", params={"refresh": True}).json()
    assert j["extend"] is True and j["oneshot_text_resident"] is True


def test_extend_rejected_below_0521(client):
    _set_fake_version("0.5.20")
    r = client.post("/api/generate/video", json={"prompt": "x", "video_submode": "extend", "extend_video": "/outputs/videos/none.mp4"})
    assert r.status_code == 400 and "0.5.21" in r.json()["detail"]


def test_extend_missing_source(client):
    _set_fake_version("0.5.21")
    r = client.post("/api/generate/video", json={"prompt": "x", "video_submode": "extend", "extend_video": "/outputs/videos/none.mp4"})
    assert r.status_code == 400 and "素材缺失" in r.json()["detail"]
    r = client.post("/api/generate/video", json={"prompt": "x", "video_submode": "extend"})
    assert r.status_code == 400 and "原视频" in r.json()["detail"]


def test_default_video_unchanged(client):
    """不选续写时命令行里不应出现 --extend，--size 照旧。"""
    _set_fake_version("0.5.21")
    client.post("/api/settings", json={"models_dir": str(ROOT / "models")})
    r = client.post("/api/generate/video", json={
        "prompt": "A lighthouse at dusk, waves rolling in.", "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "lora": "none", "size": "640x352", "seconds": 3})
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = json.loads((BIN / "last_render.json").read_text())["argv"]
    assert "--extend" not in argv and argv[argv.index("--size") + 1] == "640x352"


@pytest.mark.skipif(not HAS_FFMPEG, reason="需要 ffmpeg / ffprobe")
@pytest.mark.parametrize("audio", [True, False])
def test_extend_e2e_join(client, audio):
    _set_fake_version("0.5.21")
    client.post("/api/settings", json={"models_dir": str(ROOT / "models")})
    src = _make_source(f"src_extend_{int(audio)}.mp4", 4.0, audio=audio)
    r = client.post("/api/generate/video", json={
        "prompt": "She turns toward the window as rain clears and footsteps fade.",
        "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "lora": "none",
        "video_submode": "extend", "extend_video": f"/outputs/videos/{src.name}",
        "seconds": 3, "seed": 42, "size": "1280x704", "upscale": "x2",
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = json.loads((BIN / "last_render.json").read_text())["argv"]
    spec = argv[argv.index("--extend") + 1]
    assert spec.endswith(":39" if audio else ":39:no-audio")
    assert int(argv[argv.index("--frames") + 1]) == 39 + 68  # 3 秒 → 72 帧 → 4×17
    assert "--size" not in argv and "--upscaler" not in argv  # 沿用原尺寸；续写忽略超分
    assert argv[argv.index("--audio") + 1] == "generate"

    res = st["last_result"]
    assert res["extend_joined"] is True and res["url"].endswith("_full.mp4")
    assert res["extend_source_url"] == f"/outputs/videos/{src.name}"
    full = ROOT / res["url"].lstrip("/")
    part = ROOT / res["extend_clip_url"].lstrip("/")
    assert full.is_file() and part.is_file()
    pf, pp = _probe(full), _probe(part)
    assert (pf["w"], pf["h"]) == (640, 352) == (pp["w"], pp["h"])
    # 完整版 = 原视频前 (4 - 39/24) 秒 + 续写 107 帧
    assert abs(pf["dur"] - ((4.0 - 39 / 24) + 107 / 24)) < 0.15, pf
    assert pf["audio"] is True  # 续写段有 AI 声音；原视频没声音时前段补静音
    assert not list((ROOT / "outputs" / "cache").glob("*_anchor.mp4"))  # 衔接段临时文件已清理


@pytest.mark.skipif(not HAS_FFMPEG, reason="需要 ffmpeg / ffprobe")
def test_extend_e2e_no_join_and_anchor_snap(client):
    _set_fake_version("0.5.21")
    client.post("/api/settings", json={"models_dir": str(ROOT / "models")})
    src = _make_source("src_extend_long.mp4", 6.5)
    r = client.post("/api/generate/video", json={
        "prompt": "The camera keeps drifting forward through the forest.", "lora": "none",
        "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "video_submode": "extend", "extend_video": str(src), "extend_anchor_frames": 100,
        "extend_join": False, "seconds": 5, "audio_mode": "none",
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = json.loads((BIN / "last_render.json").read_text())["argv"]
    # 静音 → 不锁声音，100 帧对齐到 5+17k 的 90 帧
    assert argv[argv.index("--extend") + 1].endswith(":90:no-audio")
    assert argv[argv.index("--audio") + 1] == "none"
    res = st["last_result"]
    assert res["extend_joined"] is False and res["url"] == res["extend_clip_url"]


@pytest.mark.skipif(not HAS_FFMPEG, reason="需要 ffmpeg / ffprobe")
def test_extend_source_too_short(client):
    _set_fake_version("0.5.21")
    client.post("/api/settings", json={"models_dir": str(ROOT / "models")})
    src = _make_source("src_extend_short.mp4", 1.0)
    r = client.post("/api/generate/video", json={"prompt": "Continue.", "video_submode": "extend",
                                                 "extend_video": str(src), "lora": "none"})
    assert r.status_code == 200
    st = _wait_idle(client)
    assert "太短" in (st.get("last_error") or ""), st
