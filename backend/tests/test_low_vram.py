"""8G 以内显卡方向（2026-12-16）：显存分档、内存预算 / 溢出目录、2B + Plato Key、预览方式、模型目录收敛。"""
import json
import os
import time
from pathlib import Path

import pytest

from tmh3_studio.engine import version as tv
from tmh3_studio.engine.lowmem import (
    PLATO_KEY,
    PLATO_TEXT_ENCODER,
    apply_lowmem_flags,
    host_memory_flags,
    text_encoder_flags,
    vram_budget_for,
)

ROOT = Path(os.environ["TMH3_STUDIO_ROOT"])
BIN = ROOT / "bin"
MODELS = ROOT / "models"
VIDEO_REQ = {
    "prompt": "A lighthouse at dusk, waves rolling in, slow push-in.",
    "checkpoint": "minimax_h3_fl2va_pruned_int8_convrot.safetensors", "lora": "none",
    "video_submode": "standard", "size": "640x352", "seconds": 3, "audio_mode": "generate", "seed": 3,
}


def _caps(v: str):
    return tv.capabilities(tv.TelaVersion(v, 5, "cli"))


def _set_fake_version(v: str) -> None:
    (BIN / "fake_version.txt").write_text(v, encoding="utf-8")
    tv.reset_cache()


@pytest.fixture(autouse=True)
def _restore(client):
    yield
    client.post("/api/settings", json={"ram_budget": "auto", "spill_dir": "", "text_encoder_mode": "auto"})
    for p in (MODELS / "text_encoders" / PLATO_TEXT_ENCODER, MODELS / "plato_keys" / PLATO_KEY):
        p.unlink(missing_ok=True)
    _set_fake_version("0.5.1")


def _wait_idle(client, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        st = client.get("/api/task").json()
        if not st["running"]:
            return st
        time.sleep(0.1)
    raise AssertionError("任务超时未结束")


def _last_argv() -> list[str]:
    return json.loads((BIN / "last_render.json").read_text())["argv"]


def _big(p: Path) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "wb") as f:
        f.truncate(2 * 1024 * 1024)


@pytest.mark.parametrize("gb,policy,want", [
    (4.0, "auto", "3gb"), (6.0, "auto", "4gb"), (8.0, "auto", "6gb"), (8.0, "low_vram", "4gb"),
    (6.0, "low_vram", "3gb"), (4.0, "low_vram", "3gb"), (12.0, "auto", "10gb"), (16.0, "auto", "14gb"),
    (24.0, "auto", ""), (24.0, "quality", ""), (0.0, "auto", ""), (0.0, "low_vram", "3gb"),
])
def test_vram_tiers(gb, policy, want):
    assert vram_budget_for(gb, policy) == want


def test_quant_flags_always_int8_vae_and_budget():
    from tmh3_studio.engine.flags import select_quant_and_lora_flags

    f = select_quant_and_lora_flags("minimax-h3-ref2va-int4.safetensors", "none", 8.0, "quality")
    j = " ".join(f)
    assert "--quant dit=w4a8" in j and "--quant vae-video-dec=int8" in j and "--vram-budget 6gb" in j
    # 旧版「画质优先 + ≥20 GB」会去掉 INT8 VAE，这条 >16G 分支已删除
    assert "vae-video-dec=int8" in " ".join(select_quant_and_lora_flags("x_int8.safetensors", "none", 24.0, "quality"))


def test_capabilities_lowmem_gates():
    assert not _caps("0.5.17").ram_budget and _caps("0.5.18").ram_budget
    assert not _caps("0.5.18").plato_key and _caps("0.5.19").plato_key
    assert not _caps("0.5.21").preview_linear and _caps("0.5.22").preview_linear
    assert _caps("0.5.22").wddm_vram_floor and not _caps("0.5.23").wddm_vram_floor
    assert _caps("0.5.22").recommended == "0.5.22" and not _caps("0.5.22").upgrade_recommended


def test_host_memory_flags():
    cfg = {"ram_budget": "16gb", "spill_dir": ' "D:\\tela-spill" '}
    assert host_memory_flags(cfg, _caps("0.5.22")) == ["--ram-budget", "16gb", "--spill-dir", "D:\\tela-spill"]
    assert host_memory_flags({"ram_budget": "auto", "spill_dir": ""}, _caps("0.5.22")) == []
    assert host_memory_flags(cfg, _caps("0.5.17")) == []  # 旧版不认识，不传


def test_text_encoder_flags(tmp_path):
    cfg = {"text_encoder_mode": "plato_2b"}
    assert text_encoder_flags({"text_encoder_mode": "auto"}, str(tmp_path), _caps("0.5.22")) == []
    with pytest.raises(RuntimeError, match="0.5.19"):
        text_encoder_flags(cfg, str(tmp_path), _caps("0.5.18"))
    with pytest.raises(RuntimeError, match="模型管家"):
        text_encoder_flags(cfg, str(tmp_path), _caps("0.5.22"))
    _big(tmp_path / "text_encoders" / PLATO_TEXT_ENCODER)
    _big(tmp_path / "plato_keys" / PLATO_KEY)
    f = text_encoder_flags(cfg, str(tmp_path), _caps("0.5.22"))
    assert f == ["--text-encoder", str(tmp_path / "text_encoders" / PLATO_TEXT_ENCODER), "--plato-key", PLATO_KEY]


def test_apply_lowmem_respects_user_args_and_strips_text_quant(tmp_path):
    _big(tmp_path / "text_encoders" / PLATO_TEXT_ENCODER)
    _big(tmp_path / "plato_keys" / PLATO_KEY)
    cfg = {"models_dir": str(tmp_path), "text_encoder_mode": "plato_2b", "ram_budget": "12gb"}
    cmd = apply_lowmem_flags(["render", "--quant", "dit=int8", "--quant", "text=int8", "--ram-budget", "8gb"],
                             cfg, _caps("0.5.22"))
    assert "text=int8" not in cmd and "dit=int8" in cmd
    assert cmd.count("--ram-budget") == 1 and cmd[cmd.index("--ram-budget") + 1] == "8gb"  # 用户写的优先
    assert cmd[cmd.index("--preview") + 1] == "linear"
    assert apply_lowmem_flags(["render"], {}, _caps("0.5.20"))[-2:] == ["--preview", "on"]


def test_catalog_drops_24g_entries():
    from tmh3_studio.engine.model_registry import MODEL_CATALOG

    ids = {m["id"] for m in MODEL_CATALOG}
    assert "dit_ref2va_int8" not in ids and "viggle_remake_swap_int8" not in ids
    assert {"qwen3vl_int4", "qwen3vl_2b_plato", "plato_key_2b"} <= ids
    assert not any("24G" in (m.get("badge", "") + m.get("desc", "")) or "24 GB" in m.get("badge", "") for m in MODEL_CATALOG)
    lite = {m["id"] for m in MODEL_CATALOG if "newbie_lite" in m.get("required_for", [])}
    assert "qwen3vl_int4" in lite and "dit_ref2va_int4" in lite and "qwen3vl_int8" not in lite
    assert not any("newbie_ms" in m.get("required_for", []) for m in MODEL_CATALOG)
    key = next(m for m in MODEL_CATALOG if m["id"] == "plato_key_2b")
    assert key["hf_repo_type"] == "dataset" and key["category"] == "plato_keys"


def _fake_dit(p: Path) -> None:
    """最小可识别的 H3 主模型：safetensors 头带 adaln_t_table，体积 > 10 MB。"""
    import struct

    p.parent.mkdir(parents=True, exist_ok=True)
    hdr = json.dumps({"adaln_t_table": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}}).encode()
    with open(p, "wb") as f:
        f.write(struct.pack("<Q", len(hdr)) + hdr)
        f.truncate(11 * 1024 * 1024)


def test_auto_pick_prefers_int4(tmp_path):
    from tmh3_studio.engine.flags import resolve_auto_checkpoint_and_lora

    d = tmp_path / "diffusion_models"
    for n in ("minimax_h3_ref2va_pruned_int8_convrot.safetensors", "minimax-h3-ref2va-int4.safetensors"):
        _fake_dit(d / n)
    ckpt, _ = resolve_auto_checkpoint_and_lora(str(tmp_path), "auto", "none", "ref2va")
    assert ckpt == "minimax-h3-ref2va-int4.safetensors"
    ckpt, _ = resolve_auto_checkpoint_and_lora(str(tmp_path), "minimax_h3_ref2va_pruned_int8_convrot.safetensors", "none", "ref2va")
    assert ckpt == "minimax_h3_ref2va_pruned_int8_convrot.safetensors"  # 显式选择不覆盖


def test_scan_text_encoder_readiness(tmp_path):
    from tmh3_studio.engine.model_registry import scan_models_directory

    _big(tmp_path / "text_encoders" / PLATO_TEXT_ENCODER)
    s = scan_models_directory(tmp_path)
    assert not s["plato_ready"]
    _big(tmp_path / "plato_keys" / PLATO_KEY)
    assert scan_models_directory(tmp_path)["plato_ready"]


def test_settings_roundtrip(client):
    r = client.post("/api/settings", json={"ram_budget": "16GB", "spill_dir": ' "D:\\spill" ', "text_encoder_mode": "plato_2b"})
    assert r.status_code == 200, r.text
    c = client.get("/api/status").json()["config"]
    assert (c["ram_budget"], c["spill_dir"], c["text_encoder_mode"]) == ("16gb", "D:\\spill", "plato_2b")
    assert client.post("/api/settings", json={"ram_budget": "7gb"}).status_code == 422


def test_bootstrap_auto_and_legacy_ms_map_to_lite(client, tmp_path, monkeypatch):
    from tmh3_studio.setup import router as setup_router

    started = []
    monkeypatch.setattr(setup_router.TASKS, "start_task", lambda *a, **k: started.append(a))  # 不真的下载
    monkeypatch.setattr(setup_router, "set_persistent_env_models", lambda *_: None)
    for bundle in ("auto", "newbie_ms"):
        r = client.post("/api/oneclick-bootstrap", json={"path": str(tmp_path / bundle), "bundle": bundle})
        assert r.status_code == 200, r.text
        assert r.json()["bundle"] == "newbie_lite"
        assert "8G 以内显卡" in started[-1][1]
        assert "qwen3vl_int4" in started[-1][3] and "qwen3vl_int8" not in started[-1][3]
    client.post("/api/settings", json={"models_dir": str(MODELS)})


def test_video_e2e_022_lowmem_flags(client):
    _set_fake_version("0.5.22")
    _big(MODELS / "text_encoders" / PLATO_TEXT_ENCODER)
    _big(MODELS / "plato_keys" / PLATO_KEY)
    client.post("/api/settings", json={"models_dir": str(MODELS), "ram_budget": "16gb", "spill_dir": "/tmp/spill",
                                       "text_encoder_mode": "plato_2b"})
    r = client.post("/api/generate/video", json=VIDEO_REQ)
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = _last_argv()
    assert argv[argv.index("--preview") + 1] == "linear"
    assert argv[argv.index("--ram-budget") + 1] == "16gb" and argv[argv.index("--spill-dir") + 1] == "/tmp/spill"
    assert argv[argv.index("--plato-key") + 1] == PLATO_KEY
    assert argv[argv.index("--text-encoder") + 1].endswith(PLATO_TEXT_ENCODER)
    assert "vae-video-dec=int8" in argv


def test_video_e2e_default_unchanged_on_020(client):
    _set_fake_version("0.5.20")
    client.post("/api/settings", json={"models_dir": str(MODELS)})
    r = client.post("/api/generate/video", json=VIDEO_REQ)
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert not st.get("last_error"), st
    argv = _last_argv()
    assert argv[argv.index("--preview") + 1] == "on"
    for flag in ("--ram-budget", "--spill-dir", "--plato-key", "--text-encoder"):
        assert flag not in argv


def test_video_e2e_plato_missing_files_fails_clearly(client):
    _set_fake_version("0.5.22")
    client.post("/api/settings", json={"models_dir": str(MODELS), "text_encoder_mode": "plato_2b"})
    r = client.post("/api/generate/video", json=VIDEO_REQ)
    assert r.status_code == 200, r.text
    st = _wait_idle(client)
    assert "Plato Key 2B" in (st.get("last_error") or ""), st
