# -*- coding: utf-8 -*-
"""llm.router — split from legacy studio/app.py."""
from __future__ import annotations

import re
import time
from typing import Any

from fastapi import HTTPException
import requests
from tmh3_studio.core.config import load_config
from tmh3_studio.llm.service import _clean_model_output, _ensure_upload_path, _extract_llm_content, _image_to_data_uri, _llm_chat_url, _llm_configured, _llm_headers, _llm_is_local, _llm_models_url, _parse_llm_json, _video_frames_to_data_uri, _vision_error
from tmh3_studio.llm.schemas import AiWritePromptReq, AnalyzeMediaReq, LlmModelsReq, LlmTestReq, PolishPromptReq
from fastapi import APIRouter

router = APIRouter()

@router.post("/api/llm/test")
def api_llm_test(req: LlmTestReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    model = (req.llm_model or cfg.get("llm_model") or "").strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请填写 API Key（本地 Ollama / LM Studio 可留空）")
    if not model:
        raise HTTPException(status_code=400, detail="请先填写模型名称")

    t0 = time.monotonic()
    try:
        resp = requests.post(
            _llm_chat_url(base),
            headers=_llm_headers(key),
            json={"model": model, "messages": [{"role": "user", "content": "Reply with OK only."}], "max_tokens": 64, "temperature": 0},
            timeout=30,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="连接超时（30秒），请检查网络、代理或接口地址。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"无法连接到接口：{exc}") from exc

    latency_ms = int((time.monotonic() - t0) * 1000)
    if resp.status_code == 401:
        raise HTTPException(status_code=502, detail="鉴权失败 (401)：API Key 无效或已过期。")
    if resp.status_code == 404:
        raise HTTPException(status_code=502, detail="路径或模型不存在 (404)：请检查 Base URL（通常以 /v1 结尾）和模型名。")
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"接口返回错误 ({resp.status_code})：{resp.text[:200].strip()}")
    try:
        data = resp.json()
    except Exception as exc:
        raise HTTPException(status_code=502, detail="接口返回的不是有效 JSON，请确认 Base URL 指向 OpenAI 兼容接口。") from exc
    return {"ok": True, "model": data.get("model") or model, "reply": _extract_llm_content(data)[:60], "latency_ms": latency_ms}


@router.post("/api/llm/models")
def api_llm_models(req: LlmModelsReq) -> dict[str, Any]:
    cfg = load_config()
    base = (req.llm_api_base or cfg.get("llm_api_base") or "").strip()
    key = (req.llm_api_key if req.llm_api_key != "" else (cfg.get("llm_api_key") or "")).strip()
    if not base:
        raise HTTPException(status_code=400, detail="请先填写接口地址（Base URL）")
    if not key and not _llm_is_local(base):
        raise HTTPException(status_code=400, detail="请先填写 API Key")
    try:
        resp = requests.get(_llm_models_url(base), headers=_llm_headers(key), timeout=15)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"拉取模型列表失败：{exc}") from exc
    if not resp.ok:
        raise HTTPException(status_code=502, detail=f"该服务商不支持拉取模型列表 ({resp.status_code})，请手动填写模型名称。")
    try:
        data = resp.json()
        raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        ids = {str(m.get("id") or m.get("name") or "").strip() for m in raw_items if isinstance(m, dict)}
        models = sorted(i for i in ids if i)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"解析模型列表失败：{exc}") from exc
    return {"ok": True, "models": models[:300]}


@router.post("/api/analyze-media")
def api_analyze_media(req: AnalyzeMediaReq) -> dict[str, Any]:
    """Looks at the uploaded role image and/or source video with the configured vision model and returns form fields."""
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『⚙ 设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    has_role = bool(req.role_image.strip())
    has_video = bool(req.guide_video.strip())
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『⚙ 设置』填写模型名称。")
    if not has_role and not has_video:
        raise HTTPException(status_code=400, detail="请先上传角色参考图或原动作视频。")

    strict = "Return STRICT JSON only — no markdown fences, no commentary. "
    if has_role:
        path = _ensure_upload_path(req.role_image)
        image_uri = _image_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form for a video generation model. The image is the reference of the NEW "
            "character that will replace a person in a video. " + strict +
            "Keys:\n"
            '- "role_desc": concise English description (20-40 words) of the visible traits that distinguish this character: '
            "gender and age impression, hair or headwear, every clothing layer with its color, notable accessories, body type. "
            "For cartoons, mascots or anime also give proportions (e.g. oversized round head, short stubby limbs) and rendering style. "
            "Only describe what is visible; do not describe the background; do not write tags like <Picture 1>.\n"
            '- "char_type": "realistic", "cartoon_3d" or "anime".\n'
            '- "is_turnaround": true only if the image is a multi-view character sheet showing the same character several times.\n'
            '- "crop_warning": if the image looks like an uncropped phone screenshot (black bars, status or UI buttons, very large blank margins), '
            "a short Chinese tip telling the user to crop it to the subject; otherwise \"\"."
        )
        user_content: Any = [
            {"type": "text", "text": "Describe the character in this reference image."},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]
    else:
        path = _ensure_upload_path(req.guide_video)
        image_uri = _video_frames_to_data_uri(path)
        sys_prompt = (
            "You help fill in a character-swap form. The image shows one frame, or several frames side by side (left to right), "
            "taken from the SOURCE video that will be edited: ONE person in it will be replaced by a new character. Decide who. " + strict +
            "Keys:\n"
            '- "target_desc": an English phrase, without a leading article, that singles out the person to replace by what makes them '
            "visually distinct from everyone else in the frames (clothing pieces and colors, position such as in the center, "
            "gender or age when obvious). Example: young man in the white dress shirt and dark tie standing in the center. "
            'If the frames show only one person, return "".\n'
            '- "shot_note": one short Chinese sentence (40 chars max) naming who you picked, so the user can confirm or edit it, '
            'e.g. "已选中画面中间穿白衬衫打领带的男生". If only one person: "单人镜头，第 1 项留空即可".\n'
            "If the frames show different people, pick the one who appears in the most frames, or the most central one."
        )
        user_content = [
            {"type": "text", "text": "Who in these source-video frames should be replaced?"},
            {"type": "image_url", "image_url": {"url": image_uri}},
        ]

    try:
        resp = requests.post(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            json={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
                "max_tokens": 1200,
            },
            timeout=60,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="看图识别超时（60秒），请重试或换一个更快的视觉模型。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    raw_text = _extract_llm_content(resp.json())
    try:
        parsed = _parse_llm_json(raw_text)
    except Exception as exc:
        raise HTTPException(status_code=502, detail="模型返回的内容不是有效 JSON，请重试或更换视觉模型。") from exc

    if has_role:
        char_type = str(parsed.get("char_type") or "").strip().lower()
        return {
            "ok": True,
            "model": model_name,
            "role_desc": str(parsed.get("role_desc") or "").strip(),
            "char_type": char_type if char_type in ("realistic", "cartoon_3d", "anime") else "realistic",
            "is_turnaround": str(parsed.get("is_turnaround")).strip().lower() in ("true", "1", "yes"),
            "crop_warning": str(parsed.get("crop_warning") or "").strip(),
        }
    target_desc = str(parsed.get("target_desc") or "").strip()
    return {
        "ok": True,
        "model": model_name,
        "target_desc": re.sub(r"^(the|a|an)\s+", "", target_desc, flags=re.I) if target_desc else "",
        "shot_note": str(parsed.get("shot_note") or "").strip(),
    }


@router.post("/api/ai-write-prompt")
def api_ai_write_prompt(req: AiWritePromptReq) -> dict[str, Any]:
    """Writes a complete prompt for the image / video panel by looking at the uploaded reference pictures.
    Tag numbering must match what the render workers pass to tela: pictures become <Picture 1..N> in upload order,
    and videos / audios are numbered per kind (<Video N>, <Audio N>)."""
    cfg = load_config()
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未配置大模型接口，请到右上角『⚙ 设置』填写支持看图的模型。")
    model_name = (cfg.get("llm_model") or "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="请先在『⚙ 设置』填写模型名称。")
    if req.mode not in ("image", "video_standard", "video_multiref", "video_fl2va"):
        raise HTTPException(status_code=400, detail=f"无效的写词模式：{req.mode}")
    image_uris = [_image_to_data_uri(_ensure_upload_path(p)) for p in req.images[:9] if p.strip()]
    if not image_uris:
        raise HTTPException(status_code=400, detail="没有参考图时请先写几句草稿，再点「AI 写提示词」。")

    pics = ", ".join(f"<Picture {i}>" for i in range(1, len(image_uris) + 1))
    unseen = [t.strip() for t in req.other_refs if re.fullmatch(r"<(?:Video|Audio) \d+>", t.strip())]
    notes = (req.user_text or "").strip()
    notes_line = (
        f" The user's notes (any language, may be rough): \"{notes[:800]}\". Use them for the scene, action, mood and spoken "
        "lines (keep spoken lines in their original language, inside quotes); ignore bracketed placeholders like [填写...]."
        if notes else " The user wrote no notes: choose a natural scene and action that fit what the pictures show."
    )
    unseen_line = (
        " The user also attached references you cannot see: " + ", ".join(unseen)
        + ". Add them the same way as the pictures: for each <Video N> a subject_definitions line '<Video N>: motion and camera "
        "reference.' and a retention_analysis line '<Video N>: attribute_transfer - transfer camera movement and motion rhythm.'; "
        "for each <Audio N> '<Audio N>: vocal timbre / rhythm reference.' and '<Audio N>: reference - retain vocal tone / musical beat.'."
        if unseen else ""
    )
    only = " Output ONLY the prompt text: no explanations, no markdown fences."
    headers_3 = "integrated_multimodal_description:\noverall_soundscape:\nnon_diegetic_music:\n"

    if req.mode == "video_multiref":
        sys_prompt = (
            "You write prompts for MiniMax-H3 Ref2VA video generation (sfumato-ai/tela). "
            f"The attached pictures are the references, in order: {pics}. Write the exact 6-section English H3 format with these "
            "headers, each on its own line, in this order:\n"
            "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\noverall_soundscape:\nnon_diegetic_music:\n"
            "subject_definitions: one line per picture, '<Subject N>: who or what is in <Picture N>' with the key visible features "
            "(identity, outfit, style). summary: '[reference generation]' plus one line on what the shot shows. retention_analysis: "
            "every <Picture N> is fully_preserved (exact identity, outfit and key visual details). detailed_description: '[Shot 1]' "
            "with concrete continuous actions and interactions between the subjects and explicit camera moves that suit how they look. "
            f"overall_soundscape: ambience and physical action sounds, no dialogue. non_diegetic_music: N/A.{unseen_line}{notes_line}{only}"
        )
    elif req.mode == "video_fl2va":
        if len(image_uris) >= 2:
            frames = "<Picture 1> is the FIRST frame and <Picture 2> is the LAST frame of one continuous shot."
        elif req.frame_role == "last":
            frames = "<Picture 1> is the FINAL frame of the shot: describe the motion that leads into it."
        else:
            frames = "<Picture 1> is the opening frame of the shot: carry the action forward naturally."
        sys_prompt = (
            "You write prompts for MiniMax-H3 first/last-frame (FL2VA) video generation (sfumato-ai/tela). " + frames
            + " Write the exact 3-section English H3 format with these headers, each on its own line:\n" + headers_3
            + "integrated_multimodal_description: start with '[Shot 1]' and describe ONE continuous camera move with physically "
            "plausible motion that leads from the first frame to the last (what the subject does, how light and the surroundings "
            "change, how the camera pushes or pans). overall_soundscape: ambience and physical action sounds. "
            f"non_diegetic_music: N/A.{notes_line}{only}"
        )
    elif req.mode == "video_standard":
        sys_prompt = (
            "You write prompts for MiniMax-H3 image-to-video generation (sfumato-ai/tela). <Picture 1> is the starting frame of the shot."
            " Write the exact 3-section English H3 format with these headers, each on its own line:\n" + headers_3
            + "integrated_multimodal_description: start with '[Shot 1] Starting from <Picture 1>, ' then describe the subject, one "
            "concrete continuous action with realistic physics, and explicit camera work ([static], [zoom], tracking). "
            f"overall_soundscape: ambience and physical action sounds. non_diegetic_music: N/A.{notes_line}{only}"
        )
    else:
        sys_prompt = (
            "You write prompts for MiniMax-H3 image generation (sfumato-ai/tela). "
            f"The attached pictures are the references, in order: {pics}. Write ONE photographic English prompt (40-100 words): "
            "shot framing, the subject and outfit taken strictly from the references (cite <Picture N> whenever a reference defines "
            "a person, outfit or object), the environment, lens and lighting (e.g. 35mm natural light, crisp direct flash), natural "
            f"skin and fabric texture. Never contradict the references. No tag spam such as 'masterpiece, 8k'.{notes_line}{only}"
        )

    content: list[dict[str, Any]] = [{"type": "text", "text": (f"Notes: {notes}" if notes else "No notes.") + " Write the prompt."}]
    for i, uri in enumerate(image_uris, 1):
        content.append({"type": "text", "text": f"<Picture {i}>:"})
        content.append({"type": "image_url", "image_url": {"url": uri}})

    try:
        resp = requests.post(
            _llm_chat_url(cfg["llm_api_base"]),
            headers=_llm_headers(cfg.get("llm_api_key", "")),
            json={
                "model": model_name,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": content},
                ],
                "temperature": 0.35,
                "max_tokens": 3000,
            },
            timeout=90,
        )
    except requests.exceptions.Timeout as exc:
        raise HTTPException(status_code=504, detail="AI 写提示词超时（90秒），请重试或换一个更快的模型。") from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型接口失败：{exc}") from exc
    if not resp.ok:
        raise _vision_error(resp, model_name)

    out = _clean_model_output(_extract_llm_content(resp.json()))
    if not out:
        raise HTTPException(status_code=502, detail="模型返回了空内容，请重试或更换模型。")
    return {"ok": True, "prompt": out, "model": model_name}


@router.post("/api/polish-prompt")
def api_polish_prompt(req: PolishPromptReq) -> dict[str, str]:
    cfg = load_config()
    text = req.raw_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="请先输入简要画面或角色要点，再调用 AI 扩写")
    if not _llm_configured(cfg):
        raise HTTPException(status_code=400, detail="尚未在右上角『⚙ 设置』配置大模型接口；无 AI 接口时可直接使用面板中自动生成的提示词，或点『📋 套用模板』按钮。")

    base_url = _llm_chat_url(cfg["llm_api_base"])

    if req.mode == "swap":
        target_raw = req.target_desc.strip()
        if target_raw:
            target_subject = f"the blurred {target_raw}" if req.blur_mode != "none" else f"the {target_raw}"
        else:
            target_subject = "the blurred person" if req.blur_mode != "none" else "the main person"
        turnaround_hint = (
            "<Picture 1> is a multi-view character turnaround sheet of ONE single character; explicitly instruct to render only ONE character matching all views of <Picture 1>. "
            if req.is_turnaround
            else ""
        )
        extra_hint = (
            f"Reference additional visual details from {', '.join(f'<Picture {i}>' for i in range(2, req.extra_ref_count + 2))}. "
            if req.extra_ref_count > 0
            else ""
        )
        if req.char_type == "cartoon_3d":
            type_hint = (
                "The target character is a 3D cartoon / chibi / mascot character (NOT a human). "
                "Translate any Chinese notes into vivid positive English visual traits (head-to-body ratio, chubby/compact body build, short limbs, surface texture, facial features, bare feet if applicable — convert negatives like '不穿鞋' into positive phrasing like 'bare round feet'). "
                "Do NOT invent human hairstyle, clothing, or tall human proportions; explicitly preserve the original 3D cartoon proportions without stretching into human limbs. "
            )
        elif req.char_type == "anime":
            type_hint = (
                "The target character is a 2D/3D anime stylized character. "
                "Translate Chinese notes into concrete positive English visual traits (anime facial proportions, hair, outfit, cel-shaded/stylized rendering) without forcing photorealistic human skin. "
            )
        else:
            type_hint = (
                "The target character is a realistic human. "
                "Translate Chinese notes into concrete positive English appearance traits (facial identity, hairstyle, outfit fabric textures). "
            )
        bg_clause = (
            "Preserve the scene background, camera motion, and lighting from <Video 1>."
            if req.keep_bg
            else "Preserve the motion rhythm and camera movement from <Video 1>, allowing a fitting new background environment."
        )
        if req.prompt_style == "h3_6section":
            sys_prompt = (
                "You are the official MiniMax-H3 Ref2VA & sfumato-ai/tela character-swap prompt engineer. "
                "Rewrite the user's character description into the exact 6-section English H3 Ref2VA format in this strict order:\n"
                "subject_definitions:\nsummary:\nretention_analysis:\ndetailed_description:\noverall_soundscape:\nnon_diegetic_music:\n"
                f"{type_hint}{turnaround_hint}{extra_hint}"
                f"State that {target_subject} is fully replaced by <Subject 1> from <Picture 1>, who stands in the same position and performs the same actions. "
                "Define the other people and the scene as a separate fully_preserved subject. "
                "In retention_analysis, mark <Subject 1> as fully_preserved (locking exact visual design and proportions) and the replaced person's motion as attribute_transfer. "
                f"{bg_clause} Set non_diegetic_music to N/A unless requested. Output ONLY the 6-section English prompt."
            )
        else:
            sys_prompt = (
                "You are the official prompt engineer for sfumato-ai/tela Ref2VA character swap. "
                "Rewrite the user's character notes into ONE concise, pure-English prompt referencing <Video 1> and <Picture 1>. "
                f"{type_hint}{turnaround_hint}{extra_hint}"
                f"Start with 'Replace {target_subject} in <Video 1> with the character from <Picture 1>', then state that the character stands "
                f"in the same position and repeats the same actions. {bg_clause} "
                "Preserve any <Picture 2>, <Picture 3> tags if present. Output ONLY the English prompt."
            )
    elif req.mode == "image":
        sys_prompt = (
            "You are the official prompt engineer for sfumato-ai/tela MiniMax-H3-Image photography. "
            "Rewrite the user's idea into a concrete, photographic English prompt (shot framing, outfit fabric textures, "
            "environment details, optical lens & lighting like 35mm natural light or direct flash, natural skin pores). "
            "Avoid tag spam like 'masterpiece, 8k, best quality'. Keep any <Picture N> tags intact. Output ONLY the prompt."
        )
    elif req.mode == "video_multiref":
        sys_prompt = (
            "You are the official MiniMax-H3 Ref2VA prompt writer (following MiniMax's h3-prompt-writing SKILL.md). "
            "Rewrite the user's request into the exact 6-section English H3 Ref2VA format in this strict order:\n"
            "subject_definitions:\n"
            "summary:\n"
            "retention_analysis:\n"
            "detailed_description:\n"
            "overall_soundscape:\n"
            "non_diegetic_music:\n"
            "Keep <Picture N>, <Video N>, <Audio N> labels consistent across sections, and keep spoken dialogue in its original language inside quotes. "
            "Output ONLY the 6-section prompt."
        )
    else:
        sys_prompt = (
            "You are the official MiniMax-H3 T2VA/I2VA/FL2VA prompt writer (following MiniMax's h3-prompt-writing SKILL.md). "
            "Rewrite the user's idea into the exact 3-section English H3 Base format in this strict order:\n"
            "integrated_multimodal_description:\n"
            "overall_soundscape:\n"
            "non_diegetic_music:\n"
            "Describe concrete camera moves ([pan], [zoom], [static], tracking), continuous physical actions, and preserve any <Picture N>, || cuts, or quoted Chinese dialogue verbatim. "
            "Output ONLY the 3-section prompt."
        )

    headers = _llm_headers(cfg.get("llm_api_key", ""))
    try:
        resp = requests.post(
            base_url,
            headers=headers,
            json={
                "model": cfg.get("llm_model") or "deepseek-chat",
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": text},
                ],
                "temperature": 0.35,
            },
            timeout=25,
        )
        if not resp.ok:
            raise HTTPException(status_code=502, detail=f"大模型接口返回错误 ({resp.status_code}): {resp.text[:160]}")
        out = _extract_llm_content(resp.json())
        return {"prompt": out, "engine": "llm"}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"调用大模型 API 失败: {exc}")
