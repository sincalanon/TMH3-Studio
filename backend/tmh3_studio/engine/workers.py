# -*- coding: utf-8 -*-
"""engine.workers — split from legacy studio/app.py."""
from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

from tmh3_studio.core.paths import OUTPUT_DIR, TELA_EXE
from tmh3_studio.core.system import find_tool
from tmh3_studio.engine.flags import IMAGE_SIZE_MAP, get_tela_render_help, write_utf8_prompt_file, align32, parse_extra_cli_args, resolve_auto_checkpoint_and_lora, seconds_to_h3_frames, select_quant_and_lora_flags
from tmh3_studio.engine.h3_prompt_format import ensure_visual_purity, format_h3_ref_prompt_auto, has_cjk_outside_dialogue, validate_h3_prompt
from tmh3_studio.engine.swap_prompt import build_swap_prompt, is_audio_path, is_complete_prompt, is_video_path, resolve_guide_mp, unwrap_nested_swap_prompt
from tmh3_studio.library.media import probe_media_file
from tmh3_studio.tasks.schemas import ImageGenReq, SwapGenReq, VideoGenReq
from tmh3_studio.tasks.manager import TASKS
from tmh3_studio.updates.service import spark_supported
from tmh3_studio.engine.refs import build_multiref
from tmh3_studio.engine.lowmem import apply_lowmem_flags
from tmh3_studio.engine.version import capabilities as tela_capabilities
from tmh3_studio.engine.viggle import (
    VIGGLE_MAX_PICTURES,
    VIGGLE_MAX_SECONDS,
    build_viggle_prompt,
    pick_viggle_checkpoint,
    viggle_quant_flags,
    viggle_render_args,
)

def worker_gen_image(req: ImageGenReq, cfg: dict[str, Any], vram_tier: float) -> dict[str, Any]:
    models_dir = cfg["models_dir"]
    size = IMAGE_SIZE_MAP.get((req.aspect, req.megapixels), "1728x2368")
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_name = f"img_{ts}_{size}.png"
    out_path = OUTPUT_DIR / "images" / out_name

    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(models_dir, req.checkpoint, req.lora, "image")
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        final_ckpt,
        "--image-vae",
        str((getattr(req, "engine", {}) or {}).get("image_vae") or "auto"),
        *select_quant_and_lora_flags(final_ckpt, final_lora, vram_gb, policy, steps=req.steps, is_video=False,
                                     loras=getattr(req, "loras", None), engine=getattr(req, "engine", None)),
        "--size",
        size,
        "--frames",
        "1",
        "--seed",
        str(req.seed),
        *parse_extra_cli_args(req.extra_args),
    ]

    refs = [r.strip() for r in req.ref_images if r.strip()]
    if not refs and req.ref_image.strip():
        refs = [req.ref_image.strip()]
    refs = refs[:9]

    prompt = req.prompt.strip()
    if refs:
        mp_cap = "0.92mp" if len(refs) <= 2 else "0.5mp"
        for rp in refs:
            cmd += ["--ref", f"{rp}:{mp_cap}"]
        if "<Picture" not in prompt:
            if len(refs) == 1:
                prompt = f"Portrait of the character from <Picture 1>, {prompt}"
            else:
                pic_tags = " and ".join(f"<Picture {i}>" for i in range(1, len(refs) + 1))
                prompt = f"Compose scene combining {pic_tags}: {prompt}"

    pfile = write_utf8_prompt_file("img", prompt)
    cmd = apply_lowmem_flags(cmd, cfg, tela_capabilities())
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]
    TASKS.log(f"执行超清生图 ({size}, 参考图数={len(refs)}) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"生图失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")
    return {
        "kind": "image",
        "url": f"/outputs/images/{out_name}",
        "name": out_name,
        "size": size,
    }


def worker_gen_video(req: VideoGenReq, cfg: dict[str, Any], vram_tier: str) -> dict[str, Any]:
    if (req.video_submode or "standard") == "extend":
        return worker_gen_extend(req, cfg, vram_tier)
    models_dir = cfg["models_dir"]
    frames = seconds_to_h3_frames(req.seconds)
    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    out_name = f"vid_{ts}_{req.seconds}s.mp4"
    out_path = OUTPUT_DIR / "videos" / out_name

    # Resolve audio argument (--audio generate | forced | <path> | none)
    audio_arg = req.audio_mode
    if req.audio_mode == "custom_file":
        if req.audio_file.strip() and Path(req.audio_file.strip()).is_file():
            audio_arg = req.audio_file.strip()
        else:
            audio_arg = "generate"
    elif req.audio_mode == "forced":
        # Ensure at least one input video has an audio track; otherwise fallback to generate
        cand_vids = [p for p in req.ref_items if is_video_path(p)]
        if cand_vids and any(probe_media_file(Path(v)).get("has_audio") for v in cand_vids):
            audio_arg = "forced"
        else:
            TASKS.log("提示：参考素材中未检测到原视频音轨，已自动切换为 AI 同步立体声生成 (generate)。")
            audio_arg = "generate"

    submode = req.video_submode or "standard"
    is_pure_t2v = (
        submode == "standard"
        and not req.ref_image.strip()
        and not any(x.strip() for x in req.ref_items)
    )
    prefer_role = "fl2va" if (submode == "fl2va" or is_pure_t2v) else "ref2va"
    effective_ckpt, effective_lora = resolve_auto_checkpoint_and_lora(
        models_dir, req.checkpoint, req.lora, prefer_role
    )
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    req_loras = getattr(req, "loras", None)
    req_engine = getattr(req, "engine", None)
    req_steps = req.steps
    if (getattr(req, "accel", "auto") or "auto") == "anyflow2":
        from tmh3_studio.engine.accel import plan_anyflow2
        from tmh3_studio.engine.version import capabilities

        acc = plan_anyflow2(models_dir, effective_ckpt, prefer_role, capabilities(),
                            steps=req.steps, engine=req_engine)
        req_loras, req_engine, req_steps = acc.loras, acc.engine, 0
        TASKS.log(f"⚡ AnyFlow 2.0 加速：{acc.lora_file}（{acc.loras[0]['mode']}）· euler · cfg 1.0 · shift 12/3 · {acc.engine['steps']} 步")
        for _w in acc.warnings:
            TASKS.log("⚠ " + _w)

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        effective_ckpt,
        *select_quant_and_lora_flags(effective_ckpt, effective_lora, vram_gb, policy, steps=req_steps, is_video=True,
                                     loras=req_loras, engine=req_engine),
        "--size",
        req.size,
        "--frames",
        str(frames),
        "--audio",
        audio_arg,
        "--seed",
        str(req.seed),
    ]

    # 长视频分窗：默认关闭。原因：--window-rope local 会让每个窗口的位置编码从 0 开始，
    # 模型把每窗都当"开场"重演，导致 15 秒视频出现 5 秒内容循环（详见 h3_prompt_format 相关验证）。
    # 实测 15 秒 / 362 帧一次性渲染在 16GB 显存下峰值约 10.7GB，不 OOM，画面连贯。
    # 如需回退旧行为（显存更紧张时），在 studio_config.json 设 "long_video_window": "on"；
    # 也可在单次请求用 extra_args 显式加 --window-frames 141 --window-overlap 39 --window-rope local。
    if req.seconds > 10 and str(cfg.get("long_video_window", "off")).lower() in ("on", "true", "1"):
        cmd += ["--window-frames", "141", "--window-overlap", "39", "--window-rope", "local"]
        if policy != "quality" and spark_supported():
            cmd += ["--spark", "on"]

    _up = (getattr(req, "upscale", "off") or "off").lower()
    if _up not in ("", "off", "none"):
        from tmh3_studio.engine.upscale import upscaler_flags
        from tmh3_studio.engine.version import capabilities as _caps

        cmd += upscaler_flags(models_dir, _up, _caps())
        TASKS.log(f"🔍 生成后 RelayVSR {_up[1:]}× 超分：{req.size} → 约 {'x'.join(str(int(n) * int(_up[1:])) for n in req.size.lower().split('x'))}")

    cmd += parse_extra_cli_args(req.extra_args)
    prompt = req.prompt.strip()

    # 服务端兜底（对齐 8899 comfyUI MCP 的 format_h3_ref_prompt_auto）：
    # 有参考素材时，把自由格式提示词强制整理成 H3 官方六段 —— 拆 [Shot N]、
    # 按总时长排时间戳、台词包 <d>[Chinese]、无台词镜头补静默约束。
    # 这一步同时解决长视频分窗时"每个窗口都演一遍全部内容"的循环问题：
    # 每个镜头带绝对时间戳，模型在分窗渲染时能定位到当前窗口该演哪一段。
    # 幂等：已是完整六段则原样返回。不做中译英；中文正文只告警不阻断。
    _n_refs = 0
    if submode == "multiref":
        _n_refs = sum(1 for x in req.ref_items
                      if x.strip() and not is_video_path(x) and not is_audio_path(x))
    elif submode == "fl2va":
        _n_refs = (1 if req.first_frame.strip() else 0) + (1 if req.last_frame.strip() else 0)
    elif req.ref_image.strip():
        _n_refs = 1
    if _n_refs > 0:
        _before = prompt
        prompt, _did_fmt = format_h3_ref_prompt_auto(prompt, duration=req.seconds, n_images=_n_refs)
        if _did_fmt:
            TASKS.log(f"提示词已按 H3 六段规范自动整理（{len(_before)} → {len(prompt)} 字符，{req.seconds}秒，{_n_refs}张参考图）")

    # 画面限定句必须无条件注入（对齐 8899 的 detail.append(_PHYSICAL_FRAME_CLAUSE)）。
    # 旧逻辑把它绑在 _did_fmt 上：完整六段提示词会直接返回 False，限定句永远不会注入，
    # H3 于是把 <d> 里的中文台词烧成画面字幕。ensure_visual_purity 幂等，重复调用安全。
    _before_purity = prompt
    prompt = ensure_visual_purity(prompt)
    if prompt != _before_purity:
        TASKS.log("已注入画面限定句：可见帧只有物理场景，台词仅属音轨（防止字幕烧录）")

    # 提交前硬拦截（对齐 8899 comfy_mcp_http.py）：
    # H3 会把六段正文里的中文（<d> 台词除外）直接烧成画面字幕。
    # 用户没明确要求字幕时，画面必须干净 —— 含中文正文一律拒绝提交，
    # 逼调用方（LibTV Agent / 网页用户）把正文改成英文，台词原文保留在 <d>[Chinese]。
    if has_cjk_outside_dialogue(prompt):
        raise RuntimeError(
            "提示词六段正文含中文（<d> 台词除外），MiniMax H3 会把中文烧成画面字幕，已阻止生成。"
            "请把 subject_definitions / summary / retention_analysis / detailed_description / "
            "overall_soundscape / non_diegetic_music 六段正文全部改写成英文；"
            "只有角色台词原文保留在 <d>[Chinese] ...</d> 里（不翻译、不改写）。"
            "若用户确实要求画面出现某个招牌/标题文字，才用英文双引号逐字写出。"
        )

    # 提交前校验（对齐 8899）：胡言乱语/乱码字幕/角色名误当台词的风险提示
    _prompt_warns = validate_h3_prompt(prompt)
    for _w in _prompt_warns:
        TASKS.log("⚠ 提示词风险：" + _w)

    if submode == "fl2va":
        help_txt = get_tela_render_help()
        ff = req.first_frame.strip()
        lf = req.last_frame.strip()
        if not ff and not lf:
            raise RuntimeError("首尾帧模式下请至少上传一张『起始首帧图』或『结束尾帧图』。")
        if "--first-frame" in help_txt and "--last-frame" in help_txt:
            if ff:
                cmd += ["--first-frame", ff]
            if lf:
                cmd += ["--last-frame", lf]
        elif "--last-ref" in help_txt and ff and lf:
            cmd += ["--ref", f"{ff}:0.92mp", "--last-ref", f"{lf}:0.92mp"]
        else:
            if ff:
                cmd += ["--ref", f"{ff}:0.92mp"]
            if lf:
                cmd += ["--ref", f"{lf}:0.92mp"]
            if ff and lf and "fl2va" not in effective_ckpt.lower() and "<Picture" not in prompt:
                prompt = (
                    f"<Picture 1> is the exact opening frame at 0.00 seconds, transitioning smoothly until the final frame matches <Picture 2>: {prompt}"
                )
    elif submode == "multiref":
        if not any(x.strip() for x in req.ref_items):
            raise RuntimeError("多参模式下请至少添加 1 个参考素材（图片/视频/音频）。")
        caps = tela_capabilities()
        plan = build_multiref(req.ref_items, req.ref_items_mp, caps)
        for _w in plan.warnings:
            TASKS.log("⚠ " + _w)
        if plan.n_videos:
            TASKS.log(f"参考视频 {plan.n_videos} 段（tela {caps.version or '未知版本'}，ABI v{caps.abi or '?'}）："
                      + "、".join(t for t in plan.tags if t.startswith("<Video")))
        cmd += plan.args
        if "<Picture" not in prompt and "<Video" not in prompt and "<Audio" not in prompt:
            prompt = f"Using multimodal references ({', '.join(plan.tags)}): {prompt}"
    else:
        if req.ref_image.strip():
            if "<Picture 1>" not in prompt:
                prompt = f"Animate <Picture 1>: {prompt}"
            cmd += ["--ref", f"{req.ref_image.strip()}:0.92mp"]

    pfile = write_utf8_prompt_file("vid", prompt)
    cmd = apply_lowmem_flags(cmd, cfg, tela_capabilities())
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]
    TASKS.log(f"执行有声视频渲染 (子模式={submode}, 模型={effective_ckpt}, 尺寸={req.size}, 时长={req.seconds}秒/{frames}帧) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"视频生成失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")
    return {
        "kind": "video",
        "url": f"/outputs/videos/{out_name}",
        "name": out_name,
        "prompt": prompt,
        "prompt_warnings": _prompt_warns,
    }


def _check_video_prompt(prompt: str) -> tuple[str, list[str]]:
    """续写用：画面限定句 + 中文正文拦截 + 风险提示（与普通视频同一套规则，但不整理六段：没有参考图）。"""
    before = prompt
    prompt = ensure_visual_purity(prompt)
    if prompt != before:
        TASKS.log("已注入画面限定句：可见帧只有物理场景，台词仅属音轨（防止字幕烧录）")
    if has_cjk_outside_dialogue(prompt):
        raise RuntimeError(
            "提示词正文含中文（<d> 台词除外），MiniMax H3 会把中文烧成画面字幕，已阻止生成。"
            "请把续写描述改写成英文；角色台词原文保留在 <d>[Chinese] ...</d> 里。"
        )
    warns = validate_h3_prompt(prompt)
    for w in warns:
        TASKS.log("⚠ 提示词风险：" + w)
    return prompt, warns


def worker_gen_extend(req: VideoGenReq, cfg: dict[str, Any], vram_tier: str) -> dict[str, Any]:
    """视频续写：截原视频末尾 → tela --extend 接着生成 → 可选拼回完整版。见 engine/extend.py。"""
    from tmh3_studio.engine.extend import join_cmd, plan_extend, resolve_extend_source, tail_cmd

    models_dir = cfg["models_dir"]
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("视频续写需要 FFmpeg 截取原视频结尾，请先在『环境与模型管理』一键安装 FFmpeg。")
    try:
        src = resolve_extend_source(req.extend_video)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    caps = tela_capabilities()
    src_meta = probe_media_file(Path(src)) if src else {}
    plan = plan_extend(src, src_meta, seconds=req.seconds, anchor_frames=req.extend_anchor_frames,
                       keep_audio=req.extend_keep_audio, audio_mode=req.audio_mode, caps=caps)
    for w in plan.warnings:
        TASKS.log("ℹ️ " + w)
    if req.audio_mode in ("forced", "custom_file"):
        TASKS.log("ℹ️ 续写的声音接着原视频由 AI 生成，已忽略『继承原声 / 外部音频』设置。")
    if (req.upscale or "off") != "off":
        TASKS.log("ℹ️ 续写暂不支持同时超分（拼接需与原视频同尺寸），已忽略超分设置。")
    audio_arg = "none" if req.audio_mode == "none" else "generate"

    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    stem = f"vid_{ts}_extend_{req.seconds}s"
    tail_path = OUTPUT_DIR / "cache" / f"{stem}_anchor.mp4"
    cont_path = OUTPUT_DIR / "videos" / f"{stem}_part.mp4"
    full_path = OUTPUT_DIR / "videos" / f"{stem}_full.mp4"

    TASKS.log(f"第 1/3 步：截取原视频结尾 {plan.anchor} 帧（{plan.anchor / 24:.2f} 秒，"
              f"{'画面 + 声音' if plan.with_audio else '仅画面'}）作为衔接段 …")
    rc = TASKS.run_cmd(tail_cmd(ffmpeg, plan, tail_path))
    if rc != 0 or not tail_path.is_file():
        raise RuntimeError("截取原视频结尾失败，请确认原视频可以正常播放")

    effective_ckpt, effective_lora = resolve_auto_checkpoint_and_lora(models_dir, req.checkpoint, req.lora, "fl2va")
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")
    req_loras, req_engine, req_steps = getattr(req, "loras", None), getattr(req, "engine", None), req.steps
    if (req.accel or "auto") == "anyflow2":
        from tmh3_studio.engine.accel import plan_anyflow2

        acc = plan_anyflow2(models_dir, effective_ckpt, "fl2va", caps, steps=req.steps, engine=req_engine)
        req_loras, req_engine, req_steps = acc.loras, acc.engine, 0
        TASKS.log(f"⚡ AnyFlow 2.0 加速：{acc.lora_file} · {acc.engine['steps']} 步")

    prompt, warns = _check_video_prompt(req.prompt.strip())
    pfile = write_utf8_prompt_file("vid", prompt)
    # 不传 --size：tela 沿用衔接段自身尺寸，锁定的画面不被重采样（tela PR #369）
    cmd = [
        str(TELA_EXE), "render", "--models", models_dir, "--checkpoint", effective_ckpt,
        *select_quant_and_lora_flags(effective_ckpt, effective_lora, vram_gb, policy, steps=req_steps, is_video=True,
                                     loras=req_loras, engine=req_engine),
        "--extend", plan.extend_spec(tail_path),
        "--frames", str(plan.total),
        "--audio", audio_arg,
        "--seed", str(req.seed),
        *parse_extra_cli_args(req.extra_args),
    ]
    cmd = apply_lowmem_flags(cmd, cfg, tela_capabilities())
    cmd += ["--prompt", f"@{pfile}", "-o", str(cont_path)]
    TASKS.log(f"第 2/3 步：tela --extend 续写（模型={effective_ckpt}，衔接 {plan.anchor} 帧 + 新增 {plan.new_frames} 帧"
              f" ≈ {plan.new_seconds:g} 秒，共 {plan.total} 帧）…")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not cont_path.is_file():
        raise RuntimeError(f"视频续写失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")

    result_path, joined = cont_path, False
    if req.extend_join and plan.head_seconds > 0.05:
        TASKS.log(f"第 3/3 步：把原视频前 {plan.head_seconds:.2f} 秒与续写段拼成完整版 …")
        try:
            cont_meta = probe_media_file(cont_path)
            rc = TASKS.run_cmd(join_cmd(ffmpeg, plan, cont_path, cont_meta, src_meta, full_path))
            if rc == 0 and full_path.is_file():
                result_path, joined = full_path, True
            else:
                TASKS.log("⚠ 拼接完整版失败，已保留续写段（可在作品库查看）")
        except Exception as exc:
            TASKS.log(f"⚠ 拼接完整版失败：{exc}；已保留续写段")
    try:
        tail_path.unlink()
    except OSError:
        pass
    src_url = ""
    try:
        rel = Path(src).resolve().relative_to(OUTPUT_DIR.resolve())
        src_url = "/outputs/" + rel.as_posix()
    except (ValueError, OSError):
        pass
    return {
        "kind": "video",
        "url": f"/outputs/videos/{result_path.name}",
        "name": result_path.name,
        "prompt": prompt,
        "prompt_warnings": warns,
        "extend_clip_url": f"/outputs/videos/{cont_path.name}",
        "extend_source_url": src_url,
        "extend_joined": joined,
    }


def worker_gen_swap(req: SwapGenReq, cfg: dict[str, Any], vram_tier: str) -> dict[str, Any]:
    models_dir = cfg["models_dir"]
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未检测到 FFmpeg，请先在顶部『环境与模型管理』点击一键安装 FFmpeg。")

    viggle = (getattr(req, "swap_engine", "ref2va") or "ref2va").lower() == "viggle"
    role_p = Path(req.role_image.strip())
    guide_p = Path(req.guide_video.strip())
    if not role_p.is_file():
        raise RuntimeError(f"找不到角色参考图：{role_p}")
    if not guide_p.is_file():
        raise RuntimeError(f"找不到原动作视频：{guide_p}")

    meta = probe_media_file(guide_p)
    target_size = req.size if req.size and req.size != "auto" else meta["suggested_size"]
    w_str, h_str = target_size.split("x")
    tw, th = align32(int(w_str)), align32(int(h_str))
    target_size = f"{tw}x{th}"

    ts = datetime.datetime.now().strftime("%m%d_%H%M%S")
    stem = f"swap_{ts}_{'viggle_' if viggle else ''}{'5s' if req.duration_mode == 'preview_5s' else 'full'}"
    out_path = OUTPUT_DIR / "swaps" / f"{stem}.mp4"
    orig_ref_path = OUTPUT_DIR / "swaps" / f"{stem}_orig_ref.mp4"
    guide_input_path = OUTPUT_DIR / "cache" / f"{stem}_guide_in.mp4"

    # Step 1: Prepare synchronized original reference segment + optional adaptive soft-blur input
    time_args: list[str] = []
    if req.duration_mode == "preview_5s":
        start_s = max(0.0, float(req.start_sec))
        if meta["duration"] > 0 and start_s >= meta["duration"]:
            start_s = 0.0
        time_args = ["-ss", f"{start_s:.2f}", "-t", "5.1"]
    elif viggle and meta["duration"] > VIGGLE_MAX_SECONDS:
        time_args = ["-t", f"{VIGGLE_MAX_SECONDS:.1f}"]
        TASKS.log(f"ℹ️ Viggle Remake 单次最长约 {VIGGLE_MAX_SECONDS} 秒（官方 226 帧），原视频 {meta['duration']:.1f} 秒，只取前 {VIGGLE_MAX_SECONDS} 秒。")
    if viggle and req.blur_mode != "none":
        TASKS.log("ℹ️ Viggle Remake 直接换未打码的原视频，已忽略柔化设置。")

    TASKS.log("第 1/2 步：正在使用 FFmpeg 对齐原视频帧率并执行防原脸残留预处理...")
    # Clean unblurred comparison clip (same exact cut & 24fps so side-by-side player stays frame-locked!)
    TASKS.run_cmd([
        ffmpeg,
        "-y",
        *time_args,
        "-i",
        str(guide_p),
        "-r",
        "24",
        "-vf",
        f"scale={tw}:{th}",
        "-c:v",
        "libx264",
        "-crf",
        "19",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(orig_ref_path),
    ])

    if viggle:
        vf = f"scale={tw}:{th}"
    elif req.blur_mode == "full_body":
        vf = f"split[main][tmp];[tmp]crop=iw*0.68:ih*0.76:iw*0.16:ih*0.10,avgblur=22[blur];[main][blur]overlay=W*0.16:H*0.10,scale={tw}:{th}"
    elif req.blur_mode == "head_only":
        vf = f"split[main][tmp];[tmp]crop=iw*0.56:ih*0.42:iw*0.22:ih*0.08,avgblur=26[blur];[main][blur]overlay=W*0.22:H*0.08,scale={tw}:{th}"
    else:
        vf = f"scale={tw}:{th}"

    rc_ff = TASKS.run_cmd([
        ffmpeg,
        "-y",
        *time_args,
        "-i",
        str(guide_p),
        "-r",
        "24",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-crf",
        "18",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(guide_input_path),
    ])
    if rc_ff != 0 or not guide_input_path.is_file():
        raise RuntimeError("FFmpeg 预处理原视频失败。")

    in_meta = probe_media_file(guide_input_path)
    if viggle:
        return _run_viggle_swap(req, cfg, vram_tier, models_dir, role_p, guide_input_path, in_meta,
                                out_path, orig_ref_path)

    # Smart audio stream check so silent videos never crash --audio forced
    if req.audio_mode in ("auto", "forced"):
        if in_meta["has_audio"]:
            final_audio = "forced"
        else:
            final_audio = "generate"
            TASKS.log("提示：检测到原动作视频不含音轨，已自动切换为 AI 同步配音 (generate) 防报错。")
    else:
        final_audio = req.audio_mode

    extra_imgs = [Path(p.strip()) for p in req.extra_ref_images if p.strip() and Path(p.strip()).is_file()][:6]

    # Assemble prompt (uses exact frontend preview/custom prompt when provided; otherwise builds consistently)
    custom_prompt = unwrap_nested_swap_prompt(req.custom_prompt)
    if custom_prompt != req.custom_prompt.strip():
        TASKS.log("ℹ️ 检测到完整提示词被外层模板重复包裹，已自动解包为内层完整指令。")
    if custom_prompt.strip():
        final_prompt = custom_prompt.strip()
    elif is_complete_prompt(req.role_desc):
        final_prompt = req.role_desc.strip()
    else:
        final_prompt = build_swap_prompt(
            role_desc=req.role_desc,
            target_desc=req.target_desc,
            char_type=req.char_type,
            prompt_style=req.prompt_style,
            is_turnaround=req.is_turnaround,
            keep_bg=req.keep_bg,
            blur_mode=req.blur_mode,
            keep_audio=final_audio == "forced",
            extra_count=len(extra_imgs),
        )

    final_ckpt, final_lora = resolve_auto_checkpoint_and_lora(models_dir, req.checkpoint, req.lora, "ref2va")
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    policy = cfg.get("vram_policy", "auto")

    cmd = [
        str(TELA_EXE),
        "render",
        "--models",
        models_dir,
        "--checkpoint",
        final_ckpt,
        *select_quant_and_lora_flags(final_ckpt, final_lora, vram_gb, policy, steps=req.steps, is_video=True,
                                     loras=getattr(req, "loras", None), engine=getattr(req, "engine", None)),
    ]
    if req.use_codecopsd and (Path(models_dir) / "loras" / "codecopsd_minimax_h3_ref2va.safetensors").is_file():
        cmd += ["--lora", "codecopsd_minimax_h3_ref2va.safetensors:1.0:ref", "--ref-tokens", "codec"]

    img_cap = "0.92mp" if not extra_imgs else "0.6mp"
    cmd += ["--ref", f"{role_p}:{img_cap}"]
    for ep in extra_imgs:
        cmd += ["--ref", f"{ep}:0.5mp"]
    guide_mp = resolve_guide_mp(req.guide_mp, req.char_type)
    if guide_mp:
        TASKS.log(f"参考视频精细度：guide_megapixels={guide_mp}（Tela 默认 0.23；卡通/Q版角色自动提高以保住头身比）")
    cmd += [
        "--ref",
        f"{guide_input_path}:{guide_mp}mp" if guide_mp else str(guide_input_path),
        "--size",
        target_size,
        "--audio",
        final_audio,
        "--seed",
        str(req.seed),
    ]

    if req.duration_mode == "full" or in_meta["duration"] > 8.0:
        cmd += ["--window-frames", "141", "--window-overlap", "39", "--window-rope", "local"]
        if policy != "quality" and spark_supported():
            cmd += ["--spark", "on"]

    cmd += parse_extra_cli_args(req.extra_args)

    pfile = write_utf8_prompt_file("swap", final_prompt)
    cmd = apply_lowmem_flags(cmd, cfg, tela_capabilities())
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]

    TASKS.log(f"第 2/2 步：启动 Tela 极速角色替换 ({target_size}, 模式={req.duration_mode}) ...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"换人渲染失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")

    return {
        "kind": "swap",
        "url": f"/outputs/swaps/{out_path.name}",
        "orig_url": f"/outputs/swaps/{orig_ref_path.name}" if orig_ref_path.is_file() else "",
        "name": out_path.name,
    }


def _run_viggle_swap(req: SwapGenReq, cfg: dict[str, Any], vram_tier: Any, models_dir: str, role_p: Path,
                     guide_input_path: Path, in_meta: dict[str, Any], out_path: Path,
                     orig_ref_path: Path) -> dict[str, Any]:
    """Viggle Remake 换人：--preset viggle-remake，参考顺序 [原视频, 角色图…]，不加 LoRA / 窗口参数。"""
    vram_gb = float(vram_tier) if isinstance(vram_tier, (int, float)) else 0.0
    ckpt = pick_viggle_checkpoint(models_dir, req.checkpoint, vram_gb)
    has_audio = bool(in_meta.get("has_audio"))
    if req.audio_mode == "generate":
        TASKS.log("ℹ️ Viggle Remake 只继承原视频声音、不生成新音轨，已按『保留原声』处理。")
    if not has_audio and req.audio_mode != "none":
        TASKS.log("提示：原视频不含音轨，Viggle Remake 成片将是静音。")

    extras = [Path(p.strip()) for p in req.extra_ref_images if p.strip() and Path(p.strip()).is_file()]
    extras = extras[: VIGGLE_MAX_PICTURES - 1]
    pin = int(req.pin_frame) if req.pin_frame is not None else -1
    n_frames = int(round(float(in_meta.get("duration") or 0) * 24))
    if pin >= 0 and n_frames and pin >= n_frames:
        raise RuntimeError(f"锁定帧号 {pin} 超出了本次原视频片段的帧数（约 {n_frames} 帧，24 fps）。")

    custom_prompt = unwrap_nested_swap_prompt(req.custom_prompt).strip()
    if custom_prompt:
        final_prompt = custom_prompt
    elif is_complete_prompt(req.role_desc):
        final_prompt = req.role_desc.strip()
    else:
        final_prompt = build_viggle_prompt(
            role_desc=req.role_desc,
            target_desc=req.target_desc,
            char_type=req.char_type,
            is_turnaround=req.is_turnaround,
            keep_bg=req.keep_bg,
            has_audio=has_audio and req.audio_mode != "none",
            extra_count=len(extras),
            pin_frame=pin,
        )
    if not final_prompt.lstrip().lower().startswith("subject_definitions:"):
        TASKS.log("⚠ Viggle Remake 官方只验证过 H3 六段式提示词，自由格式效果可能不稳定。")

    size = ""
    if req.size and req.size != "auto":
        size = req.size
    elif (req.viggle_mp or "").strip():
        size = f"{req.viggle_mp.strip()}mp"

    cmd = [
        str(TELA_EXE),
        "render",
        "--preset",
        "viggle-remake",
        "--models",
        models_dir,
        "--checkpoint",
        ckpt,
        *viggle_quant_flags(ckpt),
        *viggle_render_args(guide=guide_input_path, pictures=[role_p, *extras], pin_frame=pin, size=size,
                            audio_mode=req.audio_mode),
        "--seed",
        str(req.seed),
    ]
    if req.steps and req.steps != 6:
        TASKS.log("ℹ️ Viggle Remake 固定 6 步（官方 knots），已忽略自定义步数。")
    cmd += parse_extra_cli_args(req.extra_args)
    pfile = write_utf8_prompt_file("swap", final_prompt)
    cmd = apply_lowmem_flags(cmd, cfg, tela_capabilities())
    cmd += ["--prompt", f"@{pfile}", "-o", str(out_path)]

    TASKS.log(f"第 2/2 步：启动 Viggle Remake 换人（{ckpt}，{'锁定第 ' + str(pin) + ' 帧' if pin >= 0 else '不锁关键帧'}）...")
    rc = TASKS.run_cmd(cmd, env={"TELA_PREVIEW_PROTO": "ansi", "NO_COLOR": ""}, capture_tela_hud=True)
    if rc != 0 or not out_path.is_file():
        raise RuntimeError(f"Viggle 换人渲染失败：{TASKS.last_tela_error() or '请点击上方完整日志查看详情'}")
    return {
        "kind": "swap",
        "url": f"/outputs/swaps/{out_path.name}",
        "orig_url": f"/outputs/swaps/{orig_ref_path.name}" if orig_ref_path.is_file() else "",
        "name": out_path.name,
        "engine": "viggle",
    }


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_worker_gen_extend = worker_gen_extend
_worker_gen_image = worker_gen_image
_worker_gen_swap = worker_gen_swap
_worker_gen_video = worker_gen_video
