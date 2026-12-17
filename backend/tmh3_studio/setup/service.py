# -*- coding: utf-8 -*-
"""setup.service — split from legacy studio/app.py."""
from __future__ import annotations

import importlib
import os
from pathlib import Path
import shutil
import sys
from typing import Any

import requests
from tmh3_studio.core.paths import BIN_DIR, TELA_EXE
from tmh3_studio.core.system import check_cuda_runtime_details, find_tool, inject_nvidia_cuda_paths, refresh_windows_path
from tmh3_studio.engine.model_registry import MODEL_CATALOG, flatten_subfolders_with_hardlinks
from tmh3_studio.tasks.manager import TASKS

def resolve_comfy_models_dir(raw_path: str) -> Path:
    p = Path(raw_path.strip().strip('"'))
    if (p / "diffusion_models").is_dir() or (p / "vae").is_dir() or p.name.lower() == "models":
        return p
    if (p / "models").is_dir():
        return p / "models"
    if (p / "ComfyUI" / "models").is_dir():
        return p / "ComfyUI" / "models"
    return p


def try_copy_cublas_from_paths(extra_roots: list[Path]) -> str:
    """Adds discovered local CUDA 12 runtime dirs to PATH without copying NVIDIA DLLs, and borrows local ffmpeg if present."""
    if os.name != "nt":
        return "已就绪"
    details = check_cuda_runtime_details()
    added_sources: list[str] = []
    if not details["ok"]:
        cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
        cur_norm = {p.rstrip("\\/").lower() for p in cur_parts}
        for dll_name in list(details["missing_dlls"]):
            candidates: list[Path] = []
            for r in extra_roots:
                if r and r.is_dir():
                    try:
                        candidates.extend(r.rglob(dll_name))
                    except OSError:
                        pass
            if candidates:
                newest = sorted(candidates, key=lambda x: x.stat().st_mtime, reverse=True)[0]
                parent_str = str(newest.parent)
                if parent_str.rstrip("\\/").lower() not in cur_norm:
                    cur_parts.insert(0, parent_str)
                    cur_norm.add(parent_str.rstrip("\\/").lower())
                added_sources.append(parent_str)
        if added_sources:
            os.environ["PATH"] = os.pathsep.join(cur_parts)
    # Also borrow ffmpeg.exe / ffprobe.exe if present in those local AI folders
    for tool_stem in ("ffmpeg", "ffprobe"):
        if not find_tool(tool_stem):
            exe = f"{tool_stem}.exe"
            for r in extra_roots:
                if r and r.is_dir():
                    found_exes = list(r.rglob(exe))
                    if found_exes:
                        shutil.copy2(str(found_exes[0]), str(BIN_DIR / exe))
                        break
    return added_sources[0] if added_sources else ("已就绪" if details["ok"] else "")


# ==============================================================================
# Environment Auto-Fixers (Full CUDA 12 Runtime DLLs + Portable FFmpeg)
# ==============================================================================
def _local_ai_search_roots() -> list[Path]:
    roots: list[Path] = []
    for p in (
        os.environ.get("CONDA_PREFIX", ""),
        str(Path(sys.executable).resolve().parent),
        r"C:\AIGC",
        r"D:\AIGC",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs"),
        os.path.join(os.environ.get("USERPROFILE", ""), "anaconda3"),
        os.path.join(os.environ.get("USERPROFILE", ""), "miniconda3"),
        r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA",
    ):
        if p and Path(p).is_dir():
            roots.append(Path(p))
    return roots


def worker_fix_cublas() -> dict[str, Any]:
    details = check_cuda_runtime_details()
    if details["ok"]:
        TASKS.log("✓ CUDA 12 全套核心运行库 (cudart / cublas / cublasLt) 已就绪！")
        return {"ok": True, "source": "already_installed"}

    TASKS.log(f"正在本机检测现有 CUDA 12 运行库 (需补齐: {', '.join(details['missing_dlls'])}) ...")
    found_dir = try_copy_cublas_from_paths(_local_ai_search_roots())
    details = check_cuda_runtime_details()
    if details["ok"]:
        TASKS.log(f"✓ 已自动关联本机现有 CUDA 12 运行库：{found_dir}")
        return {"ok": True, "source": found_dir}

    missing = details["missing_dlls"]
    pkgs: list[str] = []
    if "cudart64_12.dll" in missing:
        pkgs.append("nvidia-cuda-runtime-cu12")
    if "cublas64_12.dll" in missing or "cublasLt64_12.dll" in missing:
        pkgs.append("nvidia-cublas-cu12")

    TASKS.log(f"⬇ 正在通过 pip 安装 NVIDIA 官方 CUDA 12 运行库包 ({', '.join(pkgs)}，保留完整官方包与许可)...")
    rc = TASKS.run_cmd([
        sys.executable,
        "-m",
        "pip",
        "install",
        "--only-binary=:all:",
        *pkgs,
        "-i",
        "https://pypi.tuna.tsinghua.edu.cn/simple",
    ])
    if rc != 0:
        TASKS.log("清华源响应超时，尝试官方 PyPI 源安装...")
        rc = TASKS.run_cmd([
            sys.executable,
            "-m",
            "pip",
            "install",
            "--only-binary=:all:",
            *pkgs,
        ])
    if rc != 0:
        raise RuntimeError("自动安装 CUDA 12 运行库失败，请检查网络连接或参考 README 手动安装 NVIDIA CUDA Toolkit 12。")

    importlib.invalidate_caches()
    injected = inject_nvidia_cuda_paths()
    if not check_cuda_runtime_details()["ok"]:
        raise RuntimeError("已执行安装但仍未检测到 CUDA 12 DLL，请重启程序或参考 README 手动安装 NVIDIA CUDA Toolkit 12。")

    TASKS.log(f"✓ 已通过官方 pip 包完整就位 CUDA 12 运行库：{', '.join(str(p) for p in injected)}")
    return {"ok": True, "packages": pkgs, "paths": [str(p) for p in injected]}


def _download_file_stream(url: str, dst: Path, label: str) -> bool:
    tmp = dst.with_suffix(dst.suffix + ".part")
    try:
        with requests.get(url, stream=True, timeout=30) as resp:
            if not resp.ok:
                return False
            total_bytes = int(resp.headers.get("content-length") or 0)
            done_bytes = 0
            last_report_mb = -5
            with open(tmp, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 512):
                    if TASKS.cancel_flag:
                        raise RuntimeError("任务已取消")
                    if not chunk:
                        continue
                    f.write(chunk)
                    done_bytes += len(chunk)
                    done_mb = int(done_bytes / (1024 * 1024))
                    if done_mb - last_report_mb >= 10:
                        last_report_mb = done_mb
                        if total_bytes > 0:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB / {total_bytes // (1024 * 1024)} MB")
                        else:
                            TASKS.log(f"  → 正在下载 {label}: {done_mb} MB")
        if tmp.is_file() and tmp.stat().st_size > 10 * 1024 * 1024:
            if dst.exists():
                dst.unlink()
            tmp.replace(dst)
            return True
    except RuntimeError:
        raise
    except Exception as exc:
        TASKS.log(f"  ⚠ 镜像直连提示 ({label}): {exc}")
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return False


def worker_fix_ffmpeg() -> dict[str, Any]:
    if find_tool("ffmpeg") and find_tool("ffprobe"):
        TASKS.log("✓ FFmpeg 与 FFprobe 音视频组件已就绪！")
        return {"ok": True}

    try_copy_cublas_from_paths(_local_ai_search_roots())
    if find_tool("ffmpeg") and find_tool("ffprobe"):
        TASKS.log("✓ 已从本机现有环境自动关联 FFmpeg 与 FFprobe！")
        return {"ok": True}

    if os.name == "nt":
        TASKS.log("⬇ 正在通过国内 HF-Mirror 高速拉取免安装绿色版 FFmpeg 与 FFprobe (无需管理员权限或 winget)...")
        for exe_name in ("ffmpeg.exe", "ffprobe.exe"):
            stem = exe_name.replace(".exe", "")
            if find_tool(stem):
                continue
            mirror_url = f"https://hf-mirror.com/lj1995/VoiceConversionWebUI/resolve/main/{exe_name}"
            ok = _download_file_stream(mirror_url, BIN_DIR / exe_name, exe_name)
            if ok:
                TASKS.log(f"  ✓ 免安装组件已就位：{BIN_DIR / exe_name}")

    if find_tool("ffmpeg") and find_tool("ffprobe"):
        return {"ok": True}

    TASKS.log("正在尝试调用系统 winget 兜底安装 FFmpeg ...")
    rc = TASKS.run_cmd([
        "winget",
        "install",
        "--id",
        "Gyan.FFmpeg",
        "-e",
        "--accept-source-agreements",
        "--accept-package-agreements",
    ])
    refresh_windows_path()
    if rc != 0 and not (find_tool("ffmpeg") and find_tool("ffprobe")):
        raise RuntimeError("自动配置 FFmpeg 未成功，请检查网络连接后重试。")
    TASKS.log(f"✓ FFmpeg 安装就绪：{find_tool('ffmpeg')}")
    return {"ok": True}


def worker_fix_all_env() -> dict[str, Any]:
    worker_fix_cublas()
    worker_fix_ffmpeg()
    return {"ok": True}


# ==============================================================================
# Smart Dual-Source Model Downloader (ModelScope -> HF-Mirror with Xet Disabled)
# ==============================================================================
def _ensure_download_sdks() -> None:
    missing: list[str] = []
    for mod, pkg in (("modelscope", "modelscope"), ("huggingface_hub", "huggingface_hub")):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pkg)
    if missing:
        TASKS.log(f"正在通过清华镜像准备下载引擎 ({', '.join(missing)}) ...")
        rc = TASKS.run_cmd([
            sys.executable,
            "-m",
            "pip",
            "install",
            "-U",
            *missing,
            "-i",
            "https://pypi.tuna.tsinghua.edu.cn/simple",
        ])
        if rc != 0:
            raise RuntimeError("安装下载组件失败，请检查网络连接。")


def worker_download_models(model_ids: list[str], models_dir: Path) -> dict[str, Any]:
    if not check_cuda_runtime_details()["ok"]:
        TASKS.log("▶ [前置环境自检 1/2] 检测到缺少 CUDA 12 运行库，正在自动静默补齐...")
        worker_fix_cublas()
    if not (find_tool("ffmpeg") and find_tool("ffprobe")):
        TASKS.log("▶ [前置环境自检 2/2] 检测到缺少 FFmpeg 音视频组件，正在自动静默配齐...")
        worker_fix_ffmpeg()
    if not model_ids:
        TASKS.log("✓ 运行环境与所选套餐模型已全部齐备！")
        return {"ok": True, "completed": []}
    _ensure_download_sdks()
    catalog_by_id = {m["id"]: m for m in MODEL_CATALOG}
    targets = [catalog_by_id[mid] for mid in model_ids if mid in catalog_by_id]
    if not targets:
        raise RuntimeError("未选择有效的模型项")

    total = len(targets)
    completed: list[str] = []

    for idx, item in enumerate(targets, start=1):
        if TASKS.cancel_flag:
            break
        cat_dir = models_dir / item["category"]
        cat_dir.mkdir(parents=True, exist_ok=True)
        final_dst = cat_dir / item["filename"]

        if final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
            TASKS.log(f"[{idx}/{total}] ✓ 已存在，自动跳过：{item['name']} ({item['filename']})")
            completed.append(item["filename"])
            continue

        TASKS.log(f"[{idx}/{total}] ⬇ 准备下载：{item['name']} (约 {item['size_gb']} GB)")
        downloaded_ok = False

        # Priority 1: ModelScope Domestic Aliyun CDN
        if item.get("ms_repo") and item.get("ms_path"):
            TASKS.log(f"  → 优先连接阿里云 ModelScope 满速源：{item['ms_repo']} ...")
            ms_script = (
                "import sys, traceback, logging\n"
                "logging.basicConfig(level=logging.INFO, format='%(levelname)s: %(message)s')\n"
                "print(f'[ModelScope] 请求仓库={sys.argv[1]} 文件={sys.argv[2]} 保存目录={sys.argv[3]}', flush=True)\n"
                "try:\n"
                "    from modelscope.hub.file_download import model_file_download\n"
                "    p = model_file_download(model_id=sys.argv[1], file_path=sys.argv[2], local_dir=sys.argv[3])\n"
                "    print('MS_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            stage_dir = models_dir if "/" in item["ms_path"] else cat_dir
            rc = TASKS.run_cmd([
                sys.executable,
                "-u",
                "-c",
                ms_script,
                item["ms_repo"],
                item["ms_path"],
                str(stage_dir),
            ])
            cand_in_stage = stage_dir / item["ms_path"]
            if rc == 0 and final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
                downloaded_ok = True
            elif rc == 0 and cand_in_stage.is_file() and cand_in_stage.stat().st_size > 5 * 1024 * 1024:
                shutil.move(str(cand_in_stage), str(final_dst))
                downloaded_ok = True
            else:
                TASKS.log("  ⚠ ModelScope 源未完成，自动切换至 HF-Mirror 国内镜像源兜底...")

        # Priority 2: HF-Mirror with HF_HUB_DISABLE_XET=1 (avoids overseas Xet throttling!)
        if not downloaded_ok and item.get("hf_repo") and item.get("hf_path"):
            TASKS.log(f"  → 连接 HF-Mirror 国内镜像高速 HTTP 直连 (已关闭海外 Xet 限速)：{item['hf_repo']} ...")
            tmp_dl = models_dir / "_studio_dl_tmp"
            tmp_dl.mkdir(parents=True, exist_ok=True)
            hf_script = (
                "import os, sys, traceback\n"
                "os.environ['HF_HUB_DISABLE_XET'] = '1'\n"
                "os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'\n"
                "print('[HF-Mirror] 镜像站=' + os.environ['HF_ENDPOINT'] + ' XET禁用=' + os.environ['HF_HUB_DISABLE_XET'] + ' 仓库=' + sys.argv[1] + ' 文件=' + sys.argv[2], flush=True)\n"
                "try:\n"
                "    from huggingface_hub import hf_hub_download\n"
                "    rt = sys.argv[4] if len(sys.argv) > 4 and sys.argv[4] else None\n"
                "    p = hf_hub_download(repo_id=sys.argv[1], filename=sys.argv[2], local_dir=sys.argv[3], repo_type=rt)\n"
                "    print('HF_DOWNLOADED_PATH=' + str(p), flush=True)\n"
                "except Exception:\n"
                "    traceback.print_exc()\n"
                "    sys.exit(1)"
            )
            rc = TASKS.run_cmd(
                [sys.executable, "-u", "-c", hf_script, item["hf_repo"], item["hf_path"], str(tmp_dl),
                 item.get("hf_repo_type") or ""],
                env={"HF_HUB_DISABLE_XET": "1", "HF_ENDPOINT": "https://hf-mirror.com"},
            )
            staged_file = tmp_dl / item["hf_path"]
            if rc == 0 and staged_file.is_file() and staged_file.stat().st_size > 5 * 1024 * 1024:
                shutil.move(str(staged_file), str(final_dst))
                if final_dst.is_file() and final_dst.stat().st_size > 5 * 1024 * 1024:
                    downloaded_ok = True
                    shutil.rmtree(str(tmp_dl), ignore_errors=True)

        if not downloaded_ok:
            raise RuntimeError(f"下载失败：{item['name']} ({item['filename']})，支持重新点击断点续传。")

        TASKS.log(f"  ✓ 下载就位：{final_dst}")
        completed.append(item["filename"])

    flatten_subfolders_with_hardlinks(models_dir)
    return {"ok": True, "completed": completed}


# ==============================================================================
# Local INT4 Quantizer (Bake 11.8GB INT4 locally from 21GB INT8 in ~20s)
# ==============================================================================
def worker_quantize_int4(models_dir: Path, src_ckpt: str, dst_name: str) -> dict[str, Any]:
    src_path = models_dir / "diffusion_models" / src_ckpt
    if not src_path.is_file():
        raise RuntimeError(f"找不到源模型：{src_path}")
    if not dst_name.endswith(".safetensors"):
        dst_name += ".safetensors"
    dst_path = models_dir / "diffusion_models" / dst_name
    cmd = [
        str(TELA_EXE),
        "quantize",
        "--models",
        str(models_dir),
        "--in",
        str(src_path),
        "-o",
        str(dst_path),
    ]
    TASKS.log(f"执行本地显卡 INT4 压制：{' '.join(cmd)}")
    rc = TASKS.run_cmd(cmd)
    if rc != 0 or not dst_path.is_file():
        raise RuntimeError("本地压制 INT4 未成功，请查看实时日志。")
    return {"ok": True, "output_model": dst_name}


# ---- 旧名兼容（Phase 1b：跨模块函数改为公开命名，旧的 _ 前缀名保留为别名）----
_resolve_comfy_models_dir = resolve_comfy_models_dir
_try_copy_cublas_from_paths = try_copy_cublas_from_paths
_worker_download_models = worker_download_models
_worker_fix_all_env = worker_fix_all_env
_worker_fix_cublas = worker_fix_cublas
_worker_fix_ffmpeg = worker_fix_ffmpeg
_worker_quantize_int4 = worker_quantize_int4
