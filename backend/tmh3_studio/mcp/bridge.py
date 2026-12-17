#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TMH3 Studio (http://127.0.0.1:17860) -> Streamable HTTP MCP 桥接。

17860 本身是 FastAPI REST 服务，不是 MCP，LibTV 桌面端不能直接连。
本桥把它的 REST 接口包装成标准 MCP 工具，供 LibTV 桌面端
「设置 -> MCP -> 添加 MCP 服务器 -> Streamable HTTP」连接。

默认监听: http://127.0.0.1:17861/mcp
健康检查: http://127.0.0.1:17861/health
只依赖 Python 标准库。
"""

import argparse
import json
import mimetypes
import os
import shutil
import time
import traceback
import urllib.parse
import urllib.request
import uuid
from typing import Any
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SERVER_NAME = "tmh3-studio-mcp-bridge"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2025-03-26"
BASE_URL = "http://127.0.0.1:17860"
# 脚本位于 <Tela 根目录>/backend/tmh3_studio/mcp/；可用 TMH3_STUDIO_ROOT 覆盖
PROJECT_ROOT = os.environ.get("TMH3_STUDIO_ROOT") or os.environ.get("TELA_STUDIO_ROOT") or os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
OUTPUT_ROOT = os.path.join(PROJECT_ROOT, "outputs")
OUTPUT_DIRS = {"image": "images", "video": "videos", "swap": "swaps"}
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".webm", ".m4a", ".mp3", ".wav"}
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge.log")

# 规划阶段强制规则：注入到 tela_workflows / tela_status 的返回值 note。
# LibTV 内置 Agent 不读 MCP instructions、也不细读工具 description，
# 但它一定会读工具返回值——这是唯一能稳定命中它规划逻辑的位置。
PLANNING_RULES = (
    "\n\n★★ 生成前必读（违反即为错误方案）★★\n"
    "1) 时长一次成型：用户要 N 秒就传 seconds=N 一次生成。禁止拆成多段分别生成、"
    "禁止 ffmpeg/时间线拼接。本引擎 15 秒可一次成型，不存在『最长 5 秒』限制。\n"
    "2) 不要写方案、不要弹确认、不要反问角色名字/细节。需求明确就直接调 "
    "tela_workflow_run 生成，用户要的是成片不是执行计划。\n"
    "3) 不要翻旧：不要读磁盘旧产物/旧 meta/缓存，也不要用 LibTV 的 "
    "get_node_details/view_video/listen_audio/search_canvas_nodes 去翻画布旧视频"
    "『确认做过没』『对比上一版』。\n"
    "4) 画面默认无字幕：台词只进音轨（<d>[Chinese] ...</d>），不烧进画面。"
    "六段正文用英文写，中文正文会被服务端拦截。【仅适用于视频】\n"
    "4b) 生图 vs 生视频必须先分清：用户要『图片/图标/海报/插画/封面/头像/logo/概念图/一张图/静态画面』"
    "等不说话、不动的静态视觉产物 → 是生图，调用 tela_generate_image，"
    "workflow 用 'Tela-minimaxH3-Image'（或 kind=image），提示词用中文自然语言即可，"
    "绝对不要套用六段模板、不要写 <d> 台词、不要当视频生成。"
    "只有用户要『视频/短片/动画/让角色说话/动起来/几秒』才是生视频，才用六段英文正文规则。\n"
    "5) 方案选择——按用户意图映射，不要瞎猜、不要一律用第一个：\n"
    "   · 用户说『最终成片/正式版/交付/高清/导出/精修/8步』→ name='pika_8step_hd'。\n"
    "   · 用户说『快速/验证效果/看个大概/草稿/试试/预览/2步/先看看』→ name='pika_2step'。\n"
    "   · 用户只说『生成视频』且没说用途 → 默认 pika_2step（快速验证，省时），"
    "并在回复末尾一句话说明用的是快速方案、要最终成片可再说。\n"
    "   · 不确定时宁可按快速方案生成，也不要默默用 8 步浪费用户时间。\n"
    "6) 批量/整个剧本：用户说『批量/一次做完/整个剧本/多段视频/N个镜头』时，"
    "必须调 tela_batch_submit 一次性提交所有镜头（jobs 数组），禁止逐个调 tela_workflow_run、"
    "禁止自己等待循环。该工具秒回，之后用 tela_batch_status 查进度。"
    "每个任务只生成它自己的视频内容，不拼接、不合并。\n"
    "7) 停止：用户说『停止/取消』——停单个传 tela_batch_cancel(job_id)，"
    "停整批传 tela_batch_cancel() 不带 job_id。"
)

MCP_INSTRUCTIONS = (
    "这是本机 TMH3 创作中台的 MCP 桥，后端是 MiniMax H3 生成引擎，只操作 TMH3 Studio"
    "（图像/视频/换脸/素材/画廊），不操作 LibTV 画布，也不会把产物自动放进 LibTV。"
    "用户用日常中文提需求即可，不要让用户填写工具参数名。\n"
    "\n"
    "【真实能力——以此为准，不要用云端模型规格或其他内置知识推断】\n"
    "1. 原生配音：视频任务原生生成音频并封装进 mp4（H.264 + AAC）。台词写进提示词的 "
    "<d>[Chinese] 原文</d>，环境音写 overall_soundscape，配乐写 non_diegetic_music。"
    "绝对不要说『本地生成无声』『台词要另想办法』『改用云端才有声音』。\n"
    "2. 多图同框：pika 类多参方案（video_submode=multiref）支持多张参考图同框，"
    "用 refs 一次传齐，不要说『一次只能吃一张图』。\n"
    "3. 时长：单次可生成 5~15 秒甚至更长（15 秒=362 帧≈15.08 秒，中台自动换算帧数，一次成型不分窗）。"
    "用户要 15 秒三镜头，用 tela_workflow_run 时必须传 overrides={\"seconds\": 15}（或顶层 seconds=15，"
    "桥接已支持），因为方案预设默认 seconds=5，顶层不传会被默认值悄悄覆盖成 5 秒！"
    "把三段镜头写进同一个提示词用 [Shot 1] [Shot 2] [Shot 3] 标好。"
    "绝对不要把一个 15 秒多镜头需求拆成 3 个 5 秒任务分别生成——那是错的，一次就能跑完；"
    "也不要生成 3 段后自己用 ffmpeg 硬切拼接。中台长视频已默认关闭分窗，一次渲染全程连贯。"
    "提交后务必核对返回的 task.title 是否写着『15 秒』；若写着 5 秒说明时长没传对，取消重提。\n"
    "4. 尺寸用 Tela 的 size 字段（如 1280x704），比例和分辨率档位由你自己换算，"
    "不要照搬 ComfyUI 那边的 resolution / aspect 字段名。\n"
    "\n"
    "【生图（静态图）——与生视频完全不同，别混用规则】\n"
    "- 用户要图片/图标/App icon/海报/插画/封面/头像/logo/概念图/一张静态图时，用 tela_generate_image；"
    "批量生图用 tela_batch_submit 且每个 job 传 kind='image'、workflow='Tela-minimaxH3-Image'。"
    "生图提示词直接用中文自然语言描述画面即可（可以带参考图 refs），"
    "绝对不要写 subject_definitions/summary 等六段，不要写 <d> 台词，不要套英文正文规则——"
    "那些是生视频专用的，套到生图上没有意义。\n"
    "- 生图不涉及时长/台词/字幕/音轨，不要传 seconds，也不要纠结『几秒一次成型』。\n"
    "\n"
    "【提示词规范（H3 官方，仅生视频）——你用英文写六段正文，台词保留中文原文】\n"
    "- 用户用中文提需求，但六段正文（subject_definitions / summary / retention_analysis / "
    "detailed_description / overall_soundscape / non_diegetic_music）必须写成英文。"
    "只有台词原文保留在 <d>[Chinese] ...</d>，不翻译、不改写。"
    "服务端会自动把非六段输入整理成六段并补静默约束，但不会中译英："
    "中文正文会被 H3 当成画面文字烧成字幕，服务端会直接拒绝提交（不会翻译、不会带病生成）。"
    "收到『正文含中文已阻止生成』的错误时，必须把六段正文全部改成英文后重新提交，不要原样重试。\n"
    "- 【强制】画面默认不出现任何字幕/文字/标题/水印/logo——用户没明确要求字幕时，成片画面必须干净。"
    "台词只属于音轨，绝不能烧成画面字幕。只有用户明确要求画面上出现某个招牌/标题时，"
    "才用英文双引号逐字写出，如 A sign reading \"OPEN\"；不要把台词写进引号，也不要把可见文字塞进 <d>。\n"
    "- 角色名不要用英文双引号括起来（不要写 character \"Lingyun\"）。角色名只写在 <Subject N> 的描述里，"
    "如 <Subject 1> is the young man in <Picture 1>。引号里的内容会被 H3 当成画面文字或该念出来的话。\n"
    "- 只有真正要角色说出口的话才用 <d>[Chinese] 原文</d>；台词必须是中文原文，"
    "不要写 <d>[English]，英文 <d> 八成是角色名被误当台词。\n"
    "- 多镜头用 [Shot 1] / [Shot 2] / [Shot 3] 分段并排时间戳；每镜写足构图/光线/动作/反应，"
    "body 太短会诱发字幕。同框说话人不超过 4 人。\n"
    "\n"
    "【防止角色胡言乱语——无台词阶段嘴乱动/乱码字幕】\n"
    "- H3 会自动填满没安排声音的时间段。无台词镜头必须写静默约束："
    "\"remains completely silent with lips naturally closed, no dialogue, no narration, no vocal sounds.\"\n"
    "- 台词结束后不能留空白：用时间戳安排『说完闭嘴 + 新动作/切镜』，中文台词约 2-3 字/秒；"
    "从不发声的角色不要分配 (Sx)。overall_soundscape 写清『只有环境音、无角色说话』。\n"
    "- 用户说『不要字幕/画面别出现文字』时，不要在提示词里写『无字幕/不要文字』这类禁令"
    "（H3 的 cfg=1 没有负面分支，禁令反而引入文字概念）；保持正文英文、只描述物理场景即可。\n"
    "\n"
    "【工具使用与任务管理】\n"
    "1) 用户用日常话提出生成需求时直接调用 tela_generate_image / tela_generate_video / "
    "tela_generate_swap，不要让用户填 checkpoint、lora、seed、steps 等机器参数；缺省值交给中台自动处理。\n"
    "2) 当用户点名某个工作流（如 pika 2步 / 8步HD / 自定义搭配）或需要同时跑多个不同 LoRA 搭配时，"
    "先用 tela_workflows 看可用预设，再用 tela_workflow_run 单个生成，或 tela_workflow_batch 一次提交多个。"
    "预设把主模型/LoRA组合/引擎参数固化成名字，只需传 prompt 和素材。本地文件先用 tela_upload_file 上传拿到 path。\n"
    "3) 中台同一时间只能跑一个任务。提交后调用 tela_task_status 轮询；完成后用 tela_gallery 找产物。"
    "不要并发提交多个生成。用户说『停/取消/不要了/别生成了』时第一件事是调用 tela_cancel_task 中断渲染，"
    "然后如实告诉用户『已取消』，不要说『还在继续请等它跑完』。\n"
    "4) 每个需求都当成全新任务处理，禁止任何形式的『先核对旧成果再决定』："
    "既不要翻磁盘旧产物/旧 meta/prompt cache，也不要用 LibTV 的 search_canvas_nodes / get_node_details / "
    "view_video / listen_audio 去翻画布上已有的视频节点、看画面、听音轨来『确认是否做过』『对比上一版』『验证效果』。"
    "画布上的旧视频与当前需求无关，翻出来只会把你带偏；即便用户引用了参考图，也只把它们当生成素材，"
    "不要顺带去查同一画布的旧成片。用户要生成就直接调 Tela 工具一次生成，不要先写方案、不要弹确认。"
    "只有用户明确点名『基于某个旧视频修改/续写』时才可以读那个节点。\n"
    "5) 需求明确就直接生成，不要先写方案再弹『确认后就开工』『按这个方案执行吗』——用户要的是成片不是方案。"
    "提交后正常等 1-4 分钟，期间只用 tela_task_status 轮询，不要自己去搜磁盘、翻输出目录或写脚本改任务。\n"
    "6) 要把 Tela 产物放进 LibTV 画布：先 tela_output_files 找到文件，再用 LibTV 内置的 "
    "project_access_context 取得允许的项目目录，用 tela_stage_output_for_libtv 把文件复制进该目录，"
    "最后把返回的 absolute_path 传给 LibTV 内置的 place_local_asset。不要把本机绝对路径直接给 "
    "create_resource_node，它只接受远端 http(s) URL。\n"
    "7) 不要把 Tela 当成云端服务去联网查资料；所有接口都在本机 127.0.0.1:17860。"
)


# ---------------------------------------------------------------- 基础工具
def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _text(text, is_error=False):
    return {"content": [{"type": "text", "text": str(text)}], "isError": bool(is_error)}


def _json(obj, is_error=False):
    return _text(json.dumps(obj, ensure_ascii=False, indent=2), is_error=is_error)


# 访问本机后端不走系统代理：开着 Clash 等全局代理时，urllib 会把 127.0.0.1 也转给代理，返回 403/502
_LOCAL_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def api_request(path, method="GET", payload=None, timeout=90, raw=False):
    """调用 Tela FastAPI。payload=None 表示无 body。"""
    data = None
    # 来源标识：让中台能区分任务由 MCP（LibTV 等外部 Agent）触发还是本软件前端触发
    headers = {"Accept": "application/json", "X-Tela-Source": "mcp"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers=headers)
    with _LOCAL_OPENER.open(req, timeout=timeout) as resp:
        body = resp.read()
    if raw:
        return body
    if not body:
        return {}
    return json.loads(body.decode("utf-8", "ignore"))


def pick(args, keys):
    return {k: args[k] for k in keys if k in args and args[k] is not None}


def require(args, key):
    value = args.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError("缺少必填参数: %s" % key)
    return value


# ---------------------------------------------------------------- 工具实现
def t_status(args):
    d = api_request("/api/status", timeout=20)
    cfg = d.get("config") or {}
    env = d.get("env") or {}
    doctor = env.get("doctor") or {}
    drv = env.get("driver") or {}
    models = d.get("models") or {}
    out = {
        "online": True,
        "backend": BASE_URL,
        "config": {
            "onboarding_done": cfg.get("onboarding_done"),
            "user_mode": cfg.get("user_mode"),
            "models_dir": cfg.get("models_dir"),
            "vram_policy": cfg.get("vram_policy"),
            "llm_enabled": d.get("llm_enabled"),
            "llm_model": cfg.get("llm_model"),
        },
        "gpu": {
            "name": drv.get("gpu_name") or doctor.get("gpu_name"),
            "vram_total_gb": drv.get("vram_total_gb"),
            "vram_free_gb": doctor.get("vram_free_gb"),
            "driver_ok": drv.get("driver_ok"),
        },
        "env": {
            "tela_exe_ok": env.get("tela_exe_ok"),
            "cublas_ok": env.get("cublas_ok"),
            "cuda_missing_dlls": env.get("cuda_missing_dlls") or [],
            "ffmpeg_ok": env.get("ffmpeg_ok"),
        },
        "models": {
            "models_dir": models.get("models_dir"),
            "exists": models.get("exists"),
            "dit_count": len(models.get("available_dit") or []),
            "lora_count": len(models.get("available_loras") or []),
            "ready_for_image": models.get("ready_for_image"),
            "ready_for_video": models.get("ready_for_video"),
            "ready_for_swap": models.get("ready_for_swap"),
        },
        "task": d.get("task") or {},
        "note": "中台状态正常时可生成。一次只跑一个任务，提交后用 tela_task_status 查进度。"
                + PLANNING_RULES,
    }
    return _json(out)


def t_list_models(args):
    d = api_request("/api/status", timeout=20)
    models = d.get("models") or {}
    catalog_missing = [
        {"id": m.get("id"), "name": m.get("name"), "size_gb": m.get("size_gb")}
        for m in (models.get("catalog") or []) if not m.get("installed")
    ]
    out = {
        "available_dit": [
            {"filename": m.get("filename"), "role": m.get("role"), "size_gb": m.get("size_gb"),
             "compatible": m.get("compatible")}
            for m in (models.get("available_dit") or [])
        ],
        "available_loras": [
            {"filename": m.get("filename"), "role": m.get("role"), "size_gb": m.get("size_gb")}
            for m in (models.get("available_loras") or [])
        ],
        "ready": {
            "image": models.get("ready_for_image"),
            "video": models.get("ready_for_video"),
            "swap": models.get("ready_for_swap"),
        },
        "missing_catalog_models": catalog_missing,
        "note": "checkpoint / lora 参数可传这里的 filename 精确值，也可留空让中台自动选择（auto）。",
    }
    return _json(out)


def t_upload_file(args):
    path = require(args, "path")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise ValueError("文件不存在: %s" % path)
    name = os.path.basename(path)
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    boundary = "----telaMcp" + uuid.uuid4().hex
    parts = []
    parts.append(("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
                  "Content-Type: %s\r\n\r\n" % (boundary, name, ctype)).encode("utf-8"))
    with open(path, "rb") as f:
        parts.append(f.read())
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    body = b"".join(parts)
    req = urllib.request.Request(
        BASE_URL + "/api/upload", data=body, method="POST",
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary,
                 "Accept": "application/json", "X-Tela-Source": "mcp"},
    )
    with _LOCAL_OPENER.open(req, timeout=120) as resp:
        result = json.loads(resp.read().decode("utf-8", "ignore"))
    result["local_path"] = path
    if result.get("url") and str(result["url"]).startswith("/"):
        result["full_url"] = BASE_URL + result["url"]
    return _json(result)


IMAGE_KEYS = ["checkpoint", "lora", "prompt", "aspect", "megapixels", "ref_image",
              "ref_images", "steps", "seed", "extra_args"]
VIDEO_KEYS = ["checkpoint", "lora", "prompt", "video_submode", "ref_image", "ref_items",
              "first_frame", "last_frame", "audio_file", "size", "seconds", "steps",
              "audio_mode", "seed", "extra_args", "accel", "upscale",
              "extend_video", "extend_anchor_frames", "extend_keep_audio", "extend_join"]
SWAP_KEYS = ["checkpoint", "lora", "use_codecopsd", "role_image", "extra_ref_images",
             "guide_video", "role_desc", "target_desc", "custom_prompt", "char_type",
             "prompt_style", "is_turnaround", "keep_bg", "blur_mode", "guide_mp",
             "duration_mode", "start_sec", "size", "steps", "audio_mode", "seed", "extra_args",
             "swap_engine", "pin_frame", "viggle_mp"]


def t_generate_image(args):
    require(args, "prompt")
    payload = pick(args, IMAGE_KEYS)
    result = api_request("/api/generate/image", "POST", payload, timeout=120)
    result["_task"] = api_request("/api/task", timeout=10)
    result["_note"] = "用 tela_task_status 轮询进度，完成后用 tela_gallery 取产物。"
    return _json(result)


def t_generate_video(args):
    require(args, "prompt")
    payload = pick(args, VIDEO_KEYS)
    result = api_request("/api/generate/video", "POST", payload, timeout=120)
    result["_task"] = api_request("/api/task", timeout=10)
    result["_note"] = "用 tela_task_status 轮询进度，完成后用 tela_gallery 取产物。"
    return _json(result)


def t_generate_swap(args):
    for k in ("role_image", "guide_video", "role_desc"):
        require(args, k)
    payload = pick(args, SWAP_KEYS)
    result = api_request("/api/generate/swap", "POST", payload, timeout=120)
    result["_task"] = api_request("/api/task", timeout=10)
    result["_note"] = "用 tela_task_status 轮询进度，完成后用 tela_gallery 取产物。"
    return _json(result)


def _resolve_workflow(name, base=None):
    return api_request("/api/workflows/resolve", "POST", {"name": name, "base": base or {}}, timeout=20)


def _wait_done(timeout=600, poll=2.0):
    """阻塞等待中台任务结束，返回 (ok, task_data)。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        d = api_request("/api/task", timeout=10)
        if not d.get("running"):
            return (not d.get("last_error")), d
        time.sleep(poll)
    return False, {"error": "等待超时", "running": True}


def t_workflows(args):
    d = api_request("/api/workflows", timeout=20)
    wfs = d.get("workflows") or {}
    out = []
    for name, wf in wfs.items():
        out.append({
            "name": name,
            "label": wf.get("label") or name,
            "kind": wf.get("kind") or "video",
            "checkpoint": wf.get("checkpoint") or "auto",
            "loras": [{"path": (l.get("path") if isinstance(l, dict) else l),
                       "weight": (l.get("weight") if isinstance(l, dict) else 1.0),
                       "mode": (l.get("mode") if isinstance(l, dict) else "")}
                      for l in (wf.get("loras") or [])],
            "defaults": wf.get("defaults") or {},
            "engine": wf.get("engine") or {},
        })
    return _json({"count": len(out), "workflows": out,
                  "note": "调用 tela_workflow_run(name=名字, prompt=..., refs=[...]) 即可生成。"
                          + PLANNING_RULES})


def t_workflow_save(args):
    name = require(args, "name")
    cfg = args.get("config")
    if not isinstance(cfg, dict):
        raise ValueError("config 必须是对象")
    return _json(api_request("/api/workflows/save", "POST", {"name": name, "config": cfg}, timeout=20))


def t_workflow_run(args):
    name = require(args, "name")
    prompt = require(args, "prompt")
    refs = args.get("refs") or args.get("ref_images") or []
    overrides = args.get("overrides") or {}
    base = {"prompt": prompt}
    if refs:
        is_video = str(args.get("kind") or "video").lower() == "video"
        if isinstance(refs, list) and len(refs) > 1:
            base["ref_items" if is_video else "ref_images"] = refs
        elif is_video:
            # 单素材同时给两个字段：standard 子模式读 ref_image(str)，multiref 只读 ref_items(list)
            one = refs[0] if isinstance(refs, list) else refs
            base["ref_image"] = one
            base["ref_items"] = [one]
        else:
            base["ref_images"] = refs if isinstance(refs, list) else [refs]
    if overrides:
        base["overrides"] = overrides
    if args.get("kind"):
        base["kind"] = args["kind"]
    # 顶层生成参数也要透传：Agent 常在 workflow_run 顶层直接写 seconds=15 / size=...，
    # 若不并入 base，方案 defaults（如 pika_2step 的 seconds=5）会悄悄覆盖，
    # 表现为「用户要 15 秒却生成 5 秒」。overrides 优先级最高，最后再覆盖回去。
    for k in VIDEO_KEYS:
        if k not in ("prompt",) and k in args and args[k] not in (None, ""):
            base[k] = args[k]
    r = _resolve_workflow(name, base)
    endpoint = r.get("endpoint") or "/api/generate/video"
    # 按 workflow 名提交：中台 apply_workflow_to_req 以 dict 形式注入 loras。
    # 直接提交 resolve 的 payload 会把 LoraSpec 经 Pydantic 对象化，导致 path 被字符串化。
    payload = {"workflow": name, "prompt": prompt}
    for k, v in base.items():
        if k not in ("kind", "overrides", "prompt"):
            payload[k] = v
    for k, v in (overrides or {}).items():
        payload[k] = v
    api_request(endpoint, "POST", payload, timeout=120)
    ok, task = _wait_done(timeout=int(args.get("wait", 600)))
    out = {"ok": ok, "workflow": name, "endpoint": endpoint, "payload": payload,
           "task": task, "result": task.get("last_result")}
    if ok:
        out["_note"] = "完成后用 tela_gallery 找产物。"
    return _json(out)


def t_workflow_batch(args):
    jobs = args.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("jobs 必须是非空数组")
    on_error = str(args.get("on_error") or "continue").lower()
    timeout = int(args.get("wait", 600))
    results = []
    api_request("/api/task/cancel", "POST", {}, timeout=10)  # 清掉残留状态
    time.sleep(1)
    for i, job in enumerate(jobs):
        if not isinstance(job, dict):
            results.append({"index": i, "ok": False, "error": "job 不是对象"})
            continue
        name = job.get("workflow") or job.get("name")
        prompt = job.get("prompt")
        if not name or not prompt:
            results.append({"index": i, "ok": False, "error": "缺少 workflow 或 prompt"})
            continue
        refs = job.get("refs") or job.get("ref_images") or []
        overrides = job.get("overrides") or {}
        base = {"prompt": prompt}
        if refs:
            base["ref_items" if job.get("kind", "video") == "video" else "ref_images"] = refs
        if overrides:
            base["overrides"] = overrides
        if job.get("kind"):
            base["kind"] = job["kind"]
        try:
            r = _resolve_workflow(name, base)
            endpoint = r.get("endpoint") or "/api/generate/video"
            payload = {"workflow": name, "prompt": prompt}
            for k, v in base.items():
                if k not in ("kind", "overrides", "prompt"):
                    payload[k] = v
            for k, v in (overrides or {}).items():
                payload[k] = v
            api_request(endpoint, "POST", payload, timeout=120)
            ok, task = _wait_done(timeout=timeout)
            results.append({"index": i, "workflow": name, "ok": ok,
                            "result": task.get("last_result"), "error": task.get("last_error") or ""})
        except Exception as e:
            results.append({"index": i, "workflow": name, "ok": False, "error": str(e)})
        if not results[-1].get("ok") and on_error == "stop":
            break
    return _json({"total": len(jobs), "done": len(results),
                  "ok_count": sum(1 for r in results if r.get("ok")), "results": results,
                  "note": "任务在桥接层串行执行：提交→轮询完成→下一个。中台同一时刻只能跑一个。"})


def t_batch_submit(args):
    """非阻塞批量提交：一次提交多个镜头，中台自动串行排队。"""
    jobs = args.get("jobs")
    if not isinstance(jobs, list) or not jobs:
        raise ValueError("jobs 必须是非空数组，每项含 prompt/workflow/label/refs/overrides")
    clean = []
    for j in jobs:
        if not isinstance(j, dict) or not str(j.get("prompt") or "").strip():
            raise ValueError("每个 job 必须有非空 prompt")
        wf = str(j.get("workflow") or "pika_2step")
        kind = str(j.get("kind") or "").strip().lower()
        # 显式 kind 优先；未指定时按工作流名推断，避免生图被当视频套六段校验
        if kind in ("image", "img", "photo", "picture", "图片", "生图"):
            kind = "image"
        elif kind in ("video", "vid", "视频") or not kind:
            kind = "image" if ("image" in wf.lower() or "生图" in wf) else "video"
        item = {
            "label": str(j.get("label") or ""),
            "workflow": wf,
            "kind": kind,
            "prompt": j["prompt"],
            "refs": j.get("refs") or j.get("ref_images") or [],
            "overrides": j.get("overrides") or {},
        }
        clean.append(item)
    payload = {
        "jobs": clean,
        "on_error": str(args.get("on_error") or "continue"),
    }
    d = api_request("/api/batch/submit", "POST", payload, timeout=30)
    out = dict(d)
    out["note"] = "已提交，中台自动串行执行。用 tela_batch_status 查进度。"
    return _json(out)


def t_batch_status(args):
    batch_id = str(args.get("batch_id") or "")
    suffix = f"?batch_id={urllib.parse.quote(batch_id)}" if batch_id else ""
    return _json(api_request("/api/batch/status" + suffix, timeout=15))


def t_batch_cancel(args):
    payload: dict[str, Any] = {}
    if args.get("job_id"):
        payload["job_id"] = args["job_id"]
    return _json(api_request("/api/batch/cancel", "POST", payload, timeout=15))


def t_batch_retry(args):
    ids = args.get("job_ids") or ([args["job_id"]] if args.get("job_id") else [])
    return _json(api_request("/api/batch/retry", "POST", {"job_ids": ids}, timeout=15))


def t_task_status(args):
    return _json(api_request("/api/task", timeout=10))


def t_cancel_task(args):
    return _json(api_request("/api/task/cancel", "POST", {}, timeout=20))


def t_gallery(args):
    d = api_request("/api/gallery", timeout=20)
    items = d.get("items") or []
    for it in items:
        url = it.get("url")
        if url and str(url).startswith("/"):
            it["download_url"] = BASE_URL + url
        orig = it.get("orig_url")
        if orig and str(orig).startswith("/"):
            it["orig_download_url"] = BASE_URL + orig
    d["items"] = items
    d["_note"] = "产物在 Tela 画廊，不在 LibTV 画布。需要进 LibTV 时自行导入 download_url。"
    return _json(d)


def t_gallery_delete(args):
    require(args, "kind")
    require(args, "name")
    return _json(api_request("/api/gallery/delete", "POST",
                             {"kind": args["kind"], "name": args["name"]}, timeout=20))


def t_polish_prompt(args):
    require(args, "mode")
    require(args, "raw_text")
    keys = ["mode", "raw_text", "has_ref_image", "blur_mode", "keep_bg", "char_type",
            "prompt_style", "is_turnaround", "extra_ref_count", "target_desc"]
    return _json(api_request("/api/polish-prompt", "POST", pick(args, keys), timeout=60))


def t_analyze_media(args):
    keys = ["role_image", "guide_video"]
    return _json(api_request("/api/analyze-media", "POST", pick(args, keys), timeout=60))


def t_ai_write_prompt(args):
    keys = ["mode", "images", "frame_role", "other_refs", "user_text"]
    return _json(api_request("/api/ai-write-prompt", "POST", pick(args, keys), timeout=60))


def t_open_folder(args):
    return _json(api_request("/api/open-folder", "POST", {}, timeout=20))


def _inside_output_root(path):
    root = os.path.abspath(OUTPUT_ROOT)
    p = os.path.abspath(path)
    return p == root or p.startswith(root + os.sep)


def t_output_files(args):
    """列出 Tela 真正落盘的图片/视频/换脸产物，供 LibTV 画布抓取。"""
    kind = str(args.get("kind") or "all").lower()
    if kind == "all":
        dirs = list(OUTPUT_DIRS.values())
    elif kind in OUTPUT_DIRS:
        dirs = [OUTPUT_DIRS[kind]]
    else:
        raise ValueError("kind 只能是 all / image / video / swap")
    try:
        limit = int(args.get("limit") or 30)
    except (TypeError, ValueError):
        limit = 30
    limit = max(1, min(limit, 200))

    items = []
    for sub in dirs:
        folder = os.path.join(OUTPUT_ROOT, sub)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            ext = os.path.splitext(name)[1].lower()
            if ext not in MEDIA_EXTS:
                continue
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            st = os.stat(path)
            if st.st_size <= 0:
                continue
            items.append({
                "kind": sub,
                "name": name,
                "absolute_path": path,
                "byte_size": st.st_size,
                "mtime": st.st_mtime,
                "mime_type": mimetypes.guess_type(name)[0] or "application/octet-stream",
            })
    items.sort(key=lambda x: x.get("mtime", 0), reverse=True)
    out = {
        "output_root": OUTPUT_ROOT,
        "items": items[:limit],
        "total": len(items),
        "_note": (
            "这是 Tela 真实落盘文件。要放进 LibTV 画布：用 LibTV 内置 project_access_context "
            "取允许目录，再调 tela_stage_output_for_libtv 复制到该目录，最后用 LibTV 内置 "
            "place_local_asset 传 absolute_path。"
        ),
    }
    return _json(out)


def t_stage_output_for_libtv(args):
    """把 outputs 下的产物复制到 LibTV 项目允许目录，供 place_local_asset 使用。"""
    src = require(args, "path")
    target_dir = require(args, "target_dir")
    if not _inside_output_root(src):
        raise ValueError("只允许复制 Tela outputs 目录下的文件: %s" % OUTPUT_ROOT)
    if not os.path.isfile(src):
        raise ValueError("源文件不存在: %s" % src)
    if not os.path.isdir(target_dir):
        raise ValueError("目标目录不存在或不是目录: %s" % target_dir)

    name = args.get("name") or os.path.basename(src)
    name = os.path.basename(str(name))
    if not name:
        raise ValueError("文件名无效")
    dest = os.path.join(target_dir, name)
    if os.path.abspath(dest) == os.path.abspath(src):
        raise ValueError("目标路径和源文件相同")
    if os.path.exists(dest):
        src_st = os.stat(src)
        dst_st = os.stat(dest)
        if dst_st.st_size != src_st.st_size or abs(dst_st.st_mtime - src_st.st_mtime) > 1:
            stem, ext = os.path.splitext(name)
            dest = os.path.join(target_dir, "%s_%s%s" % (stem, int(time.time()), ext))
    shutil.copy2(src, dest)
    st = os.stat(dest)
    return _json({
        "absolute_path": os.path.abspath(dest),
        "byte_size": st.st_size,
        "mime_type": mimetypes.guess_type(dest)[0] or "application/octet-stream",
        "ready_for_place_local_asset": True,
        "_note": "现在把 absolute_path 作为 path 传给 LibTV 内置 place_local_asset，即可在画布建节点。",
    })


# ---------------------------------------------------------------- 工具清单
TOOLS = [
    {
        "name": "tela_status",
        "description": "检查本机 TMH3 创作中台是否在线、显卡/环境/模型是否就绪。不生成内容，可随时调用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_list_models",
        "description": "列出中台已安装的 DiT 主模型与 LoRA 文件名、是否就绪。只有用户点名某个模型时才需要调用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_upload_file",
        "description": "把本机绝对路径的图片/视频/音频上传到 Tela 中台，返回 path 供生成工具当参考素材使用。用户给了本地文件路径时先调这个。",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "本机文件绝对路径"}},
            "required": ["path"],
        },
    },
    {
        "name": "tela_generate_image",
        "description": (
            "用 Tela 中台生成静态图片（图标/海报/插画/封面/头像等）。提示词直接用中文自然语言描述画面即可，"
            "不要套视频的六段模板、不要写 <d> 台词。用户用日常话提需求时直接调用，"
            "不要追问 checkpoint/lora/seed 等参数，留空由中台自动选。提交后立即返回，用 tela_task_status 查进度。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "画面描述"},
                "aspect": {"type": "string", "description": "比例如 9:16 / 16:9 / 1:1"},
                "megapixels": {"type": "string", "description": "像素档位如 4mp"},
                "ref_image": {"type": "string", "description": "单张参考图 path，来自 tela_upload_file"},
                "ref_images": {"type": "array", "items": {"type": "string"}, "description": "多张参考图 path，最多 9 张"},
                "checkpoint": {"type": "string"}, "lora": {"type": "string"},
                "steps": {"type": "integer"}, "seed": {"type": "integer"}, "extra_args": {"type": "string"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "tela_generate_video",
        "description": (
            "用 Tela 中台生成视频。用户用日常话提需求时直接调用，不要追问机器参数，也不要先写方案弹确认。"
            "可传参考图/首尾帧/参考音频；提交后立即返回，用 tela_task_status 轮询。"
            "\n★ 时长：单次可跑 5~15 秒甚至更长（15 秒=362 帧），一次成型。用户要 15 秒多镜头就一次提交 seconds=15，"
            "把三个镜头写进同一提示词的 [Shot 1/2/3]，绝不要拆成 3 个 5 秒任务，也不要分段后用 ffmpeg 拼接。"
            "\n★ 提示词：你用英文写六段正文，只有台词用 <d>[Chinese] 中文原文</d>；中文正文会被 H3 烧成画面字幕并被服务端拦截。"
            "画面默认无字幕/文字/标题/水印（用户没明确要求就必须是干净画面），不要写『无字幕』这类禁令。"
            "每镜写足构图/光线/动作/反应；无台词镜头写静默约束，台词后不留空白。"
            "\n★ 禁止先核对旧成果：不要翻磁盘旧产物，也不要用 LibTV 的 search_canvas_nodes / get_node_details / "
            "view_video / listen_audio 去翻画布上的旧视频节点做对比验证。每个需求当全新任务处理，直接生成，不要弹方案确认。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "视频画面描述"},
                "seconds": {"type": "integer", "description": "时长秒数，默认 5；15 秒多镜头一次提交 15，不要拆成 3 段分别生成"},
                "size": {"type": "string", "description": "分辨率如 1280x704；默认交给中台"},
                "video_submode": {"type": "string", "description": "视频子模式，默认 standard；extend = 视频续写（接着 extend_video 的结尾继续生成，seconds 为新增时长，需 tela ≥ 0.5.21）"},
                "extend_video": {"type": "string", "description": "视频续写的原视频 path（video_submode=extend 时必填）"},
                "extend_anchor_frames": {"type": "integer", "description": "续写衔接段帧数，取原视频末尾，0 = 自动 39 帧"},
                "extend_keep_audio": {"type": "boolean", "description": "衔接段同时锁定原视频声音，默认 true"},
                "extend_join": {"type": "boolean", "description": "生成后拼成「原视频 + 续写」完整版，默认 true"},
                "ref_image": {"type": "string", "description": "参考图 path"},
                "ref_items": {"type": "array", "items": {"type": "string"}, "description": "多个参考素材 path"},
                "first_frame": {"type": "string", "description": "首帧图 path"},
                "last_frame": {"type": "string", "description": "尾帧图 path"},
                "audio_file": {"type": "string", "description": "参考音频 path"},
                "audio_mode": {"type": "string", "description": "音频模式，默认 generate"},
                "checkpoint": {"type": "string"}, "lora": {"type": "string"},
                "steps": {"type": "integer"}, "seed": {"type": "integer"}, "extra_args": {"type": "string"},
                "accel": {"type": "string", "enum": ["auto", "anyflow2"], "description": "采样加速：auto（默认）或 anyflow2 = NVIDIA AnyFlow 2.0 四步（需 tela ≥ 0.5.6 且已下载对应 LoRA）"},
                "upscale": {"type": "string", "enum": ["off", "x2", "x4"], "description": "生成后 RelayVSR 超分：off（默认）/ x2（tela ≥ 0.5.19）/ x4（tela ≥ 0.5.20），需已下载对应超分模型"},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "tela_generate_swap",
        "description": "用 Tela 中台做角色替换/视频换脸：需要角色图、引导视频、角色描述。path 都来自 tela_upload_file。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "role_image": {"type": "string", "description": "角色图 path"},
                "guide_video": {"type": "string", "description": "引导视频 path"},
                "role_desc": {"type": "string", "description": "角色描述"},
                "target_desc": {"type": "string"}, "custom_prompt": {"type": "string"},
                "extra_ref_images": {"type": "array", "items": {"type": "string"}},
                "char_type": {"type": "string"}, "prompt_style": {"type": "string"},
                "is_turnaround": {"type": "boolean"}, "keep_bg": {"type": "boolean"},
                "blur_mode": {"type": "string"}, "guide_mp": {"type": "string"},
                "duration_mode": {"type": "string"}, "start_sec": {"type": "number"},
                "size": {"type": "string"}, "audio_mode": {"type": "string"},
                "checkpoint": {"type": "string"}, "lora": {"type": "string"},
                "use_codecopsd": {"type": "boolean"}, "steps": {"type": "integer"},
                "seed": {"type": "integer"}, "extra_args": {"type": "string"},
                "swap_engine": {"type": "string", "enum": ["ref2va", "viggle"], "description": "换人模式：ref2va（默认）或 viggle = Viggle Remake（原视频不用打码、不串发型衣服，需已下载 Viggle 换人模型）"},
                "pin_frame": {"type": "integer", "description": "仅 viggle：角色图是从原视频第几帧改画的（锁定为关键帧），-1 不锁"},
                "viggle_mp": {"type": "string", "description": "仅 viggle：输出精细度，空 = 0.38MP，0.57 = 更清晰更慢"},
            },
            "required": ["role_image", "guide_video", "role_desc"],
        },
    },
    {
        "name": "tela_workflows",
        "description": "列出所有已保存的命名工作流预设（每个预设固化了主模型、LoRA 组合、引擎参数）。调用 tela_workflow_run 前可先看有哪些名字可用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_workflow_save",
        "description": "新增或修改一个命名工作流预设。config 含 kind(image/video/swap)、checkpoint、loras[{path,weight,mode}]、defaults{size,seconds,aspect...}、engine{quant_*,sampler,cfg,shift,vram_budget}。保存后前端和 MCP 立即可用。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "工作流名（即 MCP 调用名），新建时只能用英文字母、数字、下划线、短横线，如 pika_2step"},
                "config": {"type": "object", "description": "预设配置对象"},
            },
            "required": ["name", "config"],
        },
    },
    {
        "name": "tela_workflow_run",
        "description": (
            "按工作流名生成：只传名字+提示词+素材，自动展开该预设的模型/LoRA/引擎参数。overrides 可单次覆盖任意字段。会等待任务完成。"
            "\n★ 时长：用户要 15 秒多镜头必须传 overrides={\"seconds\": 15}（预设默认 5 秒会覆盖顶层参数），"
            "一次提交 [Shot 1/2/3] 写在同一提示词里。绝不要拆成 3 个 5 秒任务分别生成再拼接——那是错的，一次就能跑完。"
            "\n★ 提示词：英文写六段正文，中文原文台词进 <d>[Chinese] ...</d>；中文正文会被服务端拦截（会烧出字幕）。"
            "画面默认无字幕/文字（未明确要求就保持干净），无台词镜头写静默约束。"
            "\n★ 不要写方案弹『确认后开工』，需求明确就直接提交；不要用 LibTV 的 view_video / listen_audio / "
            "get_node_details 去翻画布旧视频做对比，直接生成。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "工作流名，见 tela_workflows"},
                "prompt": {"type": "string", "description": "画面描述"},
                "refs": {"type": "array", "items": {"type": "string"}, "description": "参考素材绝对路径列表"},
                "overrides": {"type": "object", "description": "可选：单次覆盖 seed/seconds/size/steps 等；15 秒需求务必传 overrides={\"seconds\": 15}，预设默认 5 秒"},
                "kind": {"type": "string", "description": "可选：image/video/swap，默认按预设"},
                "wait": {"type": "integer", "description": "等待秒数，默认 600"},
            },
            "required": ["name", "prompt"],
        },
    },
    {
        "name": "tela_workflow_batch",
        "description": "旧版批量工具（阻塞等待，长批次会超时）。批量任务请改用 tela_batch_submit + tela_batch_status。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "jobs": {"type": "array", "items": {"type": "object"}, "description": "任务数组"},
                "on_error": {"type": "string", "description": "continue(默认) 或 stop：某个失败后是否继续"},
                "wait": {"type": "integer", "description": "每个任务等待秒数，默认 600"},
            },
            "required": ["jobs"],
        },
    },
    {
        "name": "tela_batch_submit",
        "description": (
            "★ 批量生成首选：一次提交多个任务，中台自动串行排队，秒回不阻塞。"
            "每项含 label/workflow/kind/prompt/refs/overrides（视频 15 秒传 overrides={\"seconds\":15}）。"
            "kind='image' 表示静态生图（workflow='Tela-minimaxH3-Image'，提示词用中文自然语言，"
            "不套六段、不写台词）；kind='video'（默认）才用六段英文正文规则。"
            "每个任务只生成它自己的内容，不拼接、不合并。"
            "提交后用 tela_batch_status 查进度，不要自己逐个调 tela_workflow_run。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "jobs": {"type": "array", "items": {"type": "object"},
                         "description": "任务数组，每项含 prompt，可选 label/workflow/kind(image|video)/refs/overrides"},
                "on_error": {"type": "string", "description": "continue(默认) 失败继续 / stop 失败停止"},
            },
            "required": ["jobs"],
        },
    },
    {
        "name": "tela_batch_status",
        "description": "查询批量任务进度：总数/每个任务的状态与参数/成功失败数。不传 batch_id 查当前批次。",
        "inputSchema": {"type": "object", "properties": {
            "batch_id": {"type": "string", "description": "可选：批次编号，不传查当前批次"},
        }},
    },
    {
        "name": "tela_batch_cancel",
        "description": "停止批量任务：传 job_id 停单个任务；不传则停止整批（含未执行的任务）。",
        "inputSchema": {"type": "object", "properties": {
            "job_id": {"type": "string", "description": "可选：要停止的任务 id，不传=停整批"},
        }},
    },
    {
        "name": "tela_batch_retry",
        "description": "复制指定任务的参数生成【新任务】重新排队执行，原任务的状态和产物不变。传 job_ids 数组或单个 job_id。",
        "inputSchema": {"type": "object", "properties": {
            "job_ids": {"type": "array", "items": {"type": "string"}, "description": "要重试的任务 id 数组"},
            "job_id": {"type": "string", "description": "单个任务 id（与 job_ids 二选一）"},
        }},
    },
    {
        "name": "tela_task_status",
        "description": "查询 Tela 中台当前任务是否运行、进度、上一条结果和错误。生成提交后用它轮询。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_cancel_task",
        "description": "停止 Tela 中台当前正在运行或排队的生成任务。用户说停止/取消时必须调用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_gallery",
        "description": "列出 Tela 画廊里的图片/视频产物，含可下载的 download_url。查生成结果时用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_gallery_delete",
        "description": "删除 Tela 画廊中的一项，需要 kind 和 name，来自 tela_gallery 返回。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string"}, "name": {"type": "string"},
            },
            "required": ["kind", "name"],
        },
    },
    {
        "name": "tela_polish_prompt",
        "description": "用中台已配置的 LLM 润色提示词。mode 传 image 或 video。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string"}, "raw_text": {"type": "string"},
                "has_ref_image": {"type": "boolean"}, "char_type": {"type": "string"},
                "prompt_style": {"type": "string"}, "target_desc": {"type": "string"},
            },
            "required": ["mode", "raw_text"],
        },
    },
    {
        "name": "tela_analyze_media",
        "description": "用中台 LLM 分析角色图或引导视频，返回文字描述。",
        "inputSchema": {
            "type": "object",
            "properties": {"role_image": {"type": "string"}, "guide_video": {"type": "string"}},
        },
    },
    {
        "name": "tela_ai_write_prompt",
        "description": "用中台 LLM 按参考图和用户文字生成提示词。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string"}, "images": {"type": "array", "items": {"type": "string"}},
                "frame_role": {"type": "string"}, "other_refs": {"type": "array", "items": {"type": "string"}},
                "user_text": {"type": "string"},
            },
        },
    },
    {
        "name": "tela_open_folder",
        "description": "打开中台产物目录（本机文件管理器）。仅用户明确要求时调用。",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tela_output_files",
        "description": (
            "列出 Tela 真实落盘的图片/视频/换脸产物（E:\\App\\Tela-H3-Studio\\outputs 下对应文件夹），"
            "含 absolute_path 和文件大小。要把中台成品放进 LibTV 画布时先调用本工具。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["all", "image", "video", "swap"],
                         "description": "只要某一类产物，默认 all"},
                "limit": {"type": "integer", "description": "最多返回几条，默认 30，按修改时间倒序"},
            },
        },
    },
    {
        "name": "tela_stage_output_for_libtv",
        "description": (
            "把 Tela outputs 下的一个产物复制到 LibTV 项目允许目录（target_dir 来自 LibTV 内置 "
            "project_access_context）。返回 absolute_path，再交给 LibTV 内置 place_local_asset "
            "就能在画布建节点。不要先直接把 Tela 原路径传给 place_local_asset。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "tela_output_files 返回的 absolute_path"},
                "target_dir": {"type": "string", "description": "LibTV project_access_context 列出的允许目录绝对路径"},
                "name": {"type": "string", "description": "可选：复制后的文件名"},
            },
            "required": ["path", "target_dir"],
        },
    },
]

TOOL_IMPL = {
    "tela_status": t_status,
    "tela_list_models": t_list_models,
    "tela_upload_file": t_upload_file,
    "tela_generate_image": t_generate_image,
    "tela_generate_video": t_generate_video,
    "tela_generate_swap": t_generate_swap,
    "tela_workflows": t_workflows,
    "tela_workflow_save": t_workflow_save,
    "tela_workflow_run": t_workflow_run,
    "tela_workflow_batch": t_workflow_batch,
    "tela_batch_submit": t_batch_submit,
    "tela_batch_status": t_batch_status,
    "tela_batch_cancel": t_batch_cancel,
    "tela_batch_retry": t_batch_retry,
    "tela_task_status": t_task_status,
    "tela_cancel_task": t_cancel_task,
    "tela_gallery": t_gallery,
    "tela_gallery_delete": t_gallery_delete,
    "tela_polish_prompt": t_polish_prompt,
    "tela_analyze_media": t_analyze_media,
    "tela_ai_write_prompt": t_ai_write_prompt,
    "tela_open_folder": t_open_folder,
    "tela_output_files": t_output_files,
    "tela_stage_output_for_libtv": t_stage_output_for_libtv,
}


# ---------------------------------------------------------------- JSON-RPC
def rpc_error(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle_message(msg):
    if not isinstance(msg, dict):
        return None
    method = msg.get("method")
    rid = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        ver = params.get("protocolVersion") or PROTOCOL_VERSION
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "protocolVersion": ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": MCP_INSTRUCTIONS,
            },
        }
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = TOOL_IMPL.get(name)
        if not fn:
            return {"jsonrpc": "2.0", "id": rid,
                    "result": _text("未知工具: %s" % name, is_error=True)}
        log("tools/call %s args=%s" % (name, json.dumps(args, ensure_ascii=False)[:300]))
        try:
            result = fn(args)
        except Exception as e:
            log("tools/call %s FAILED: %s\n%s" % (name, e, traceback.format_exc()[-900:]))
            result = _text("工具执行出错: %s" % e, is_error=True)
        return {"jsonrpc": "2.0", "id": rid, "result": result}
    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"resources": []}}
    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"prompts": []}}
    if rid is None:
        return None
    return rpc_error(rid, -32601, "Method not found: %s" % method)


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = SERVER_NAME + "/" + SERVER_VERSION

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200, extra_headers=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _send_empty(self, status=202, extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/health":
            self._send_json({"ok": True, "server": SERVER_NAME, "backend": BASE_URL,
                             "tools": [t["name"] for t in TOOLS]})
            return
        if path == "/mcp":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            try:
                import time
                while True:
                    self.wfile.write(b"d\r\n: keepalive\n\n\r\n")
                    self.wfile.flush()
                    time.sleep(15)
            except (BrokenPipeError, ConnectionResetError, OSError):
                return
        self._send_json({"error": "not found"}, status=404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path != "/mcp":
            self._send_json({"error": "not found"}, status=404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            msg = json.loads(raw.decode("utf-8"))
        except Exception as e:
            self._send_json(rpc_error(None, -32700, "Parse error: %s" % e), status=400)
            return

        extra = {}
        if isinstance(msg, dict) and msg.get("method") == "initialize":
            extra["Mcp-Session-Id"] = uuid.uuid4().hex
            ci = (msg.get("params") or {}).get("clientInfo")
            log("INIT clientInfo=%s session=%s ua=%s proto=%s accept=%s" % (
                json.dumps(ci, ensure_ascii=False) if ci is not None else "null",
                extra["Mcp-Session-Id"][:8],
                (self.headers.get("User-Agent") or "")[:200],
                (self.headers.get("Mcp-Protocol-Version") or "")[:40],
                (self.headers.get("Accept") or "")[:120],
            ))

        batch = isinstance(msg, list)
        responses = []
        for m in (msg if batch else [msg]):
            r = handle_message(m)
            if r is not None:
                responses.append(r)
        if not responses:
            self._send_empty(202, extra)
            return
        self._send_json(responses if batch else responses[0], extra_headers=extra)

    def do_DELETE(self):
        if urllib.parse.urlparse(self.path).path == "/mcp":
            self._send_empty(200)
        else:
            self._send_json({"error": "not found"}, status=404)


def main():
    global BASE_URL
    ap = argparse.ArgumentParser(description="TMH3 Studio Streamable HTTP MCP 桥接")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=17861)
    ap.add_argument("--backend", default=BASE_URL)
    a = ap.parse_args()
    BASE_URL = a.backend.rstrip("/")

    log("Tela MCP 桥接启动: http://%s:%d/mcp" % (a.host, a.port))
    log("后端 TMH3 Studio: %s" % BASE_URL)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("收到中断，退出")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
