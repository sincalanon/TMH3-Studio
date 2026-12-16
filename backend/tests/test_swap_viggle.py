"""视频换人：Ref2VA（原链路）与 Viggle Remake（--preset viggle-remake）两种模式，用假 tela + 真 ffmpeg 端到端验证。"""
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from tmh3_studio.engine import version as tv
from tmh3_studio.engine.viggle import (
    build_viggle_prompt,
    pick_viggle_checkpoint,
    viggle_quant_flags,
    viggle_render_args,
)

ROOT = Path(os.environ["TMH3_STUDIO_ROOT"])
BIN = ROOT / "bin"
MODELS = ROOT / "models"
VIGGLE_CKPT = "viggle_remake_swap_pruned_int8_convrot.safetensors"


def _wait_idle(client, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("task did not finish")


def _last_argv():
    return json.loads((BIN / "last_render.json").read_text())["argv"]


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("swapmedia")
    vid = d / "guide.mp4"
    img = d / "role.png"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=24:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-shortest", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(vid)], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=orange:size=256x384",
                    "-frames:v", "1", str(img)], check=True)
    return {"video": str(vid), "image": str(img)}


@pytest.fixture()
def viggle_ckpt():
    d = MODELS / "diffusion_models"
    d.mkdir(parents=True, exist_ok=True)
    p = d / VIGGLE_CKPT
    with open(p, "wb") as f:
        f.truncate(12 * 1024 * 1024)  # 稀疏文件；扫描主模型时会跳过 < 10 MB 的文件
    tv.reset_cache()
    (BIN / "fake_version.txt").write_text("0.5.20", encoding="utf-8")
    yield p
    p.unlink(missing_ok=True)
    (BIN / "fake_version.txt").write_text("0.5.1", encoding="utf-8")
    tv.reset_cache()


def test_viggle_prompt_is_six_section_description():
    p = build_viggle_prompt(role_desc="silver-haired girl in a red jacket", target_desc="man in the white shirt",
                            extra_count=1, pin_frame=12)
    heads = [l for l in p.splitlines() if l.endswith(":") and "_" in l or l in ("summary:",)]
    assert heads == ["subject_definitions:", "summary:", "retention_analysis:", "detailed_description:",
                     "overall_soundscape:", "non_diegetic_music:"]
    assert "source frame 12" in p and "<Picture 2>" in p
    assert "Replace" not in p  # 官方建议：描述目标视频，不写指令
    assert "the man in the white shirt" in p
    assert "Silence." in build_viggle_prompt(role_desc="x", has_audio=False)


def test_viggle_args_order_and_pins(tmp_path):
    g, a, b = tmp_path / "g.mp4", tmp_path / "a.png", tmp_path / "b.png"
    args = viggle_render_args(guide=g, pictures=[a, b], pin_frame=12, audio_mode="none")
    refs = [args[i + 1] for i, x in enumerate(args) if x == "--ref"]
    assert refs == [f"{g}:0.28mp", str(a), str(b)]  # 原视频在前
    assert args[args.index("--pins") + 1] == "12,none"
    assert args[args.index("--audio") + 1] == "none"
    assert "--pins" not in viggle_render_args(guide=g, pictures=[a])
    with pytest.raises(RuntimeError):
        viggle_render_args(guide=g, pictures=[])


def test_viggle_checkpoint_pick_and_quant(tmp_path):
    d = tmp_path / "diffusion_models"
    d.mkdir()
    with pytest.raises(RuntimeError, match="模型管家"):
        pick_viggle_checkpoint(str(tmp_path), "auto", 24)
    for n in (VIGGLE_CKPT, "viggle-remake-swap-int4.safetensors", "viggle-remake-edit-int4.safetensors"):
        with open(d / n, "wb") as f:
            f.truncate(2 * 1024 * 1024)
    # 8G 以内显卡方向：自动一律先选 INT4，不再按 24 GB 切 INT8；INT8 仍可显式指定
    assert pick_viggle_checkpoint(str(tmp_path), "auto", 24) == "viggle-remake-swap-int4.safetensors"
    assert pick_viggle_checkpoint(str(tmp_path), "auto", 8) == "viggle-remake-swap-int4.safetensors"
    assert pick_viggle_checkpoint(str(tmp_path), VIGGLE_CKPT, 8) == VIGGLE_CKPT
    assert pick_viggle_checkpoint(str(tmp_path), "minimax_h3_ref2va_pruned_int8_convrot.safetensors", 8) == "viggle-remake-swap-int4.safetensors"
    assert viggle_quant_flags(VIGGLE_CKPT) == ["--quant", "dit=int8", "--quant", "text=int8"]
    assert viggle_quant_flags("viggle-remake-swap-int4.safetensors") == ["--quant", "dit=w4a8"]
    assert viggle_quant_flags("viggle-remake-swap-nvfp4.safetensors") == []


def test_status_keeps_viggle_out_of_h3_list(client, viggle_ckpt):
    client.post("/api/settings", json={"models_dir": str(MODELS)})
    m = client.get("/api/status").json()["models"]
    assert all("viggle" not in x["filename"] for x in m.get("available_dit", []))
    assert [x["filename"] for x in m["available_viggle"]] == [VIGGLE_CKPT]


def test_swap_viggle_e2e(client, media, viggle_ckpt):
    client.post("/api/settings", json={"models_dir": str(MODELS)})
    r = client.post("/api/generate/swap", json={
        "swap_engine": "viggle", "role_image": media["image"], "guide_video": media["video"],
        "role_desc": "silver-haired girl in a red jacket", "target_desc": "dancer",
        "duration_mode": "full", "blur_mode": "head_only", "pin_frame": 0, "seed": 7, "viggle_mp": "0.57",
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = _last_argv()
    assert argv[argv.index("--preset") + 1] == "viggle-remake"
    assert argv[argv.index("--checkpoint") + 1] == VIGGLE_CKPT
    refs = [argv[i + 1] for i, x in enumerate(argv) if x == "--ref"]
    assert refs[0].endswith("_guide_in.mp4:0.28mp") and refs[1] == media["image"]
    assert argv[argv.index("--pins") + 1] == "0"
    assert argv[argv.index("--size") + 1] == "0.57mp"
    for bad in ("--lora", "--window-frames", "--audio"):
        assert bad not in argv
    prompt = Path(argv[argv.index("--prompt") + 1][1:]).read_text(encoding="utf-8")
    assert prompt.startswith("subject_definitions:")
    # 12 秒原视频按 Viggle 单次上限截到约 9.4 秒；未做柔化
    guide = refs[0].rsplit(":", 1)[0]
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", guide],
                               capture_output=True, text=True).stdout.strip())
    assert 9.0 <= dur <= 9.8


def test_swap_ref2va_unchanged(client, media, viggle_ckpt):
    client.post("/api/settings", json={"models_dir": str(MODELS)})
    r = client.post("/api/generate/swap", json={
        "role_image": media["image"], "guide_video": media["video"], "role_desc": "girl in a red jacket",
        "checkpoint": "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "lora": "none", "seed": 3,
    })
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = _last_argv()
    assert "--preset" not in argv and "--pins" not in argv
    refs = [argv[i + 1] for i, x in enumerate(argv) if x == "--ref"]
    assert refs[0].startswith(media["image"])  # Ref2VA：角色图在前，原视频在后
    assert "viggle" not in argv[argv.index("--checkpoint") + 1]


def test_swap_viggle_missing_model(client, media):
    (BIN / "fake_version.txt").write_text("0.5.20", encoding="utf-8")
    client.post("/api/settings", json={"models_dir": str(MODELS)})
    client.post("/api/generate/swap", json={"swap_engine": "viggle", "role_image": media["image"],
                                             "guide_video": media["video"], "role_desc": "x"})
    st = _wait_idle(client)
    assert "Viggle Remake" in (st.get("last_error") or "")


def test_swap_preview_prompt(client):
    r = client.post("/api/swap/preview-prompt", json={"swap_engine": "viggle", "role_desc": "red fox mascot", "extra_count": 9})
    assert r.status_code == 200 and r.json()["prompt"].startswith("subject_definitions:")
    assert "<Picture 4>" in r.json()["prompt"] and "<Picture 5>" not in r.json()["prompt"]
    r = client.post("/api/swap/preview-prompt", json={"role_desc": "red fox mascot", "target_desc": "man in blue"})
    assert r.json()["prompt"].startswith("Replace the man in blue in <Video 1>")
