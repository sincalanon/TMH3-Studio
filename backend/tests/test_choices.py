"""Phase 1b：枚举字段改为 Literal 后的行为——规整大小写 / 空白 / 空串，非法值 422 且带中文提示。"""
import pytest
from pydantic import ValidationError

from tmh3_studio.core.choices import IMAGE_ASPECTS, IMAGE_MEGAPIXELS
from tmh3_studio.schemas import ImageGenReq, SwapGenReq, VideoGenReq  # 兼容层仍可导入
from tmh3_studio.tasks.schemas import BatchSubmitReq, LoraSpec


def test_aspect_table_matches_engine_size_map():
    from tmh3_studio.engine.flags import IMAGE_SIZE_MAP

    assert set(IMAGE_SIZE_MAP) == {(a, m) for a in IMAGE_ASPECTS for m in IMAGE_MEGAPIXELS}


def test_mode_sets_match_engine_tables():
    from typing import get_args

    from tmh3_studio.engine.accel import ACCEL_MODES
    from tmh3_studio.engine.upscale import UPSCALE_MODES

    lit = lambda f: set(get_args(VideoGenReq.model_fields[f].annotation))  # noqa: E731
    assert lit("accel") == set(ACCEL_MODES)
    assert lit("upscale") == set(UPSCALE_MODES)


def test_normalisation():
    v = VideoGenReq(prompt="x", video_submode=" MultiRef ", audio_mode="", upscale="X4")
    assert (v.video_submode, v.audio_mode, v.upscale) == ("multiref", "generate", "x4")
    s = SwapGenReq(role_image="a", guide_video="b", role_desc="c", swap_engine="Viggle", blur_mode="")
    assert (s.swap_engine, s.blur_mode) == ("viggle", "none")
    assert ImageGenReq(prompt="x", megapixels="8MP").megapixels == "8mp"
    assert LoraSpec(path="a").mode == ""
    assert BatchSubmitReq(jobs=[]).on_error == "continue"


@pytest.mark.parametrize("model,kw", [
    (ImageGenReq, {"prompt": "x", "aspect": "5:4"}),
    (ImageGenReq, {"prompt": "x", "megapixels": "2mp"}),
    (VideoGenReq, {"prompt": "x", "audio_mode": "loud"}),
    (LoraSpec, {"path": "a", "mode": "merge"}),
])
def test_invalid_values_rejected(model, kw):
    with pytest.raises(ValidationError):
        model(**kw)


def test_http_422_has_chinese_message(client):
    r = client.post("/api/generate/video", json={"prompt": "x", "audio_mode": "loud"})
    assert r.status_code == 422
    msgs = [d["msg"] for d in r.json()["detail"]]
    assert any("audio_mode 取值无效" in m and "generate" in m and " or " not in m for m in msgs), msgs


def test_openapi_exposes_enums(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    assert schemas["VideoGenReq"]["properties"]["upscale"]["enum"] == ["off", "x2", "x4"]
    assert "21:9" in schemas["ImageGenReq"]["properties"]["aspect"]["enum"]
