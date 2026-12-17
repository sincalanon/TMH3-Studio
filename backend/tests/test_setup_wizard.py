"""Phase 4 首次配置向导：硬件检测接口（假 4 / 6 / 8 / 12 / 16 / 24 GB 卡）与完成 / 跳过标记。"""
import pytest

from tmh3_studio.setup import hardware as hw


def _fake(monkeypatch, gpu="NVIDIA GeForce RTX 4060", vram=8.0, ram=32.0):
    monkeypatch.setattr(hw, "inspect_nvidia_driver", lambda: {
        "has_gpu": vram > 0, "gpu_name": gpu if vram > 0 else "", "driver_version": "580.00",
        "vram_total_gb": vram, "driver_ok": vram > 0})
    monkeypatch.setattr(hw, "get_host_ram_gb", lambda: ram)


@pytest.mark.parametrize("vram,tier,budget,res,secs", [
    (4.0, "4G", "3gb", 360, 5), (6.0, "6G", "4gb", 480, 5), (8.0, "8G", "6gb", 720, 8),
    (12.0, "12G", "10gb", 720, 10), (16.0, "16G", "14gb", 1080, 10), (24.0, ">16G", "auto", 1080, 10),
    (0.0, "unknown", "auto", 360, 5),
])
def test_hardware_tiers(client, monkeypatch, vram, tier, budget, res, secs):
    _fake(monkeypatch, vram=vram)
    r = client.get("/api/setup/hardware")
    assert r.status_code == 200, r.text
    j = r.json()
    assert (j["vram_tier"], j["vram_budget"], j["video_max_res"], j["video_max_seconds"]) == (tier, budget, res, secs)
    assert j["bundle"] == "newbie_lite"
    ids = {m["id"] for m in j["bundle_models"]}
    assert {"qwen3vl_int4", "dit_ref2va_int4"} <= ids and "qwen3vl_int8" not in ids
    assert any("16 GB" in w for w in j["warnings"]) is (tier == ">16G")


@pytest.mark.parametrize("name,support", [
    ("NVIDIA GeForce RTX 4060 Laptop GPU", "ok"), ("NVIDIA GeForce RTX 3060 Ti", "ok"), ("NVIDIA GeForce RTX 5060", "ok"),
    ("NVIDIA GeForce RTX 2060", "source_build"), ("NVIDIA GeForce GTX 1660 SUPER", "source_build"),
    ("NVIDIA GeForce GTX 1060 6GB", "unsupported"), ("NVIDIA A100-SXM4-40GB", "unsupported"), ("", "unknown"),
])
def test_gpu_support(name, support):
    assert hw.gpu_support(name)[0] == support


def test_low_ram_suggests_plato(client, monkeypatch):
    _fake(monkeypatch, ram=7.8)
    j = client.get("/api/setup/hardware").json()
    assert j["suggested_text_encoder"] == "plato_2b" and any("极省内存" in w for w in j["warnings"])
    _fake(monkeypatch, ram=15.8)
    assert client.get("/api/setup/hardware").json()["suggested_text_encoder"] == "auto"


def test_onboarding_flag_via_settings(client):
    assert client.post("/api/settings", json={"onboarding_done": False}).status_code == 200
    assert client.get("/api/status").json()["config"]["onboarding_done"] is False
    client.post("/api/settings", json={"onboarding_done": True})
    assert client.get("/api/status").json()["config"]["onboarding_done"] is True
