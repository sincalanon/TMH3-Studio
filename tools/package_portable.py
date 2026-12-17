#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Windows 免安装包（Phase 5）：tela + CUDA 运行库 + 嵌入式 Python + 后端 + 前端 dist [+ Tauri 壳]。

在任意系统上都能跑（Linux / macOS 上用 pip 的 --platform win_amd64 交叉下载 Windows 轮子）：

    cd frontend && npm ci && npm run build && cd ..
    python3 tools/package_portable.py                    # 下载 tela（推荐版本）+ Python，生成 zip
    python3 tools/package_portable.py --tauri-exe desktop-tauri/src-tauri/target/release/tmh3-studio.exe

目录结构（与 desktop-tauri 的 main.rs、backend/scripts/bootstrap.ps1 约定一致）：

    TMH3-Studio-<版本>-win-x64/
      TMH3-Studio.exe            Tauri 桌面壳（有 --tauri-exe 时）
      启动 TMH3 Studio.bat        没有桌面壳 / 壳打不开时用（走 bootstrap.ps1，会打开浏览器）
      python_embeded/            Python 嵌入版 + 依赖（site-packages）
      backend/  frontend/dist/  bin/tela.exe + CUDA 12 DLL  assets/  presets/  workflows.json
      licenses/                  tela 的 LICENSE 与第三方声明
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PY_VERSION = "3.12.8"
DEPS = ["fastapi>=0.110.0", "uvicorn>=0.29.0", "python-multipart>=0.0.9", "requests>=2.31.0",
        "modelscope>=1.15.0", "huggingface_hub>=0.24.0", "mcp>=1.2"]
TELA_KEEP = ("bin/", "assets/", "presets/")  # lib/ include/ 是给 C/C++ 集成用的，不打包


def recommended_tela() -> str:
    src = (REPO / "backend/tmh3_studio/engine/version.py").read_text(encoding="utf-8")
    return re.search(r'RECOMMENDED_TELA\s*=\s*"([\d.]+)"', src).group(1)


def app_version() -> str:
    src = (REPO / "backend/tmh3_studio/__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', src)
    return m.group(1) if m else "2.0.0"


def download(url: str, dst: Path) -> Path:
    if dst.is_file() and dst.stat().st_size > 0:
        print(f"  · 已缓存 {dst.name}")
        return dst
    print(f"  ⬇ {url}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, length=1 << 20)
    tmp.replace(dst)
    return dst


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".ruff_cache"))


def stage_app(stage: Path, tela_version: str) -> None:
    print("▶ 复制后端 / 前端 / 方案库")
    dist = REPO / "frontend/dist"
    if not (dist / "index.html").is_file():
        sys.exit("✗ 找不到 frontend/dist/index.html，请先 cd frontend && npm ci && npm run build")
    copy_tree(REPO / "backend/tmh3_studio", stage / "backend/tmh3_studio")
    copy_tree(REPO / "backend/scripts", stage / "backend/scripts")
    for f in ("requirements.txt", "pyproject.toml"):
        shutil.copy2(REPO / "backend" / f, stage / "backend" / f)
    copy_tree(dist, stage / "frontend/dist")
    for f in ("workflows.json", "LICENSE", "README.md", "CHANGELOG.md"):
        if (REPO / f).is_file():
            shutil.copy2(REPO / f, stage / f)
    (stage / "bin").mkdir(exist_ok=True)
    (stage / "bin/tela.version").write_text(tela_version + "\n", encoding="utf-8")
    bat = (REPO / "start-tela-studio.bat").read_text(encoding="utf-8")
    (stage / "启动 TMH3 Studio.bat").write_text(bat.replace("\n", "\r\n").replace("\r\r\n", "\r\n"), encoding="utf-8")


def stage_python(stage: Path, cache: Path) -> None:
    print(f"▶ 嵌入式 Python {PY_VERSION} + 依赖")
    major_minor = "".join(PY_VERSION.split(".")[:2])
    z = download(f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip",
                 cache / f"python-{PY_VERSION}-embed-amd64.zip")
    pydir = stage / "python_embeded"
    with zipfile.ZipFile(z) as zf:
        zf.extractall(pydir)
    # 嵌入版默认不读 site-packages：打开 import site，并把 backend/ 加进搜索路径
    pth = pydir / f"python{major_minor}._pth"
    pth.write_text(f"python{major_minor}.zip\n.\nLib\\site-packages\n..\\backend\nimport site\n", encoding="utf-8")
    site = pydir / "Lib/site-packages"
    site.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "pip", "install", "--no-cache-dir", "--target", str(site),
           "--platform", "win_amd64", "--python-version", PY_VERSION.rsplit(".", 1)[0],
           "--implementation", "cp", "--only-binary=:all:", "--upgrade", *DEPS]
    print("  $", " ".join(cmd[3:8]), "…")
    subprocess.run(cmd, check=True)
    for junk in site.glob("**/__pycache__"):
        shutil.rmtree(junk, ignore_errors=True)


def stage_tela(stage: Path, cache: Path, version: str, cuda: str) -> None:
    print(f"▶ tela v{version}（Windows {cuda}，含 CUDA 12 运行库）")
    base = f"https://github.com/sfumato-ai/tela/releases/download/v{version}"
    name = f"tela-windows-x86_64-{cuda}.zip" if cuda else "tela-windows-x86_64.zip"
    z = download(f"{base}/{name}", cache / f"v{version}" / name)
    sums = download(f"{base}/SHA256SUMS.txt", cache / f"v{version}" / "SHA256SUMS.txt").read_text()
    want = next((ln.split()[0] for ln in sums.splitlines() if ln.strip().endswith(name)), "")
    if want:
        got = sha256(z)
        if got != want:
            z.unlink()
            sys.exit(f"✗ {name} 校验失败（{got} ≠ {want}），已删除缓存，请重跑")
        print("  ✓ SHA256 校验通过")
    with zipfile.ZipFile(z) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            n = info.filename
            if n.startswith(TELA_KEEP):
                out = stage / n
            elif n in ("LICENSE", "THIRD_PARTY_NOTICES.txt"):
                out = stage / "licenses" / ("tela-LICENSE.txt" if n == "LICENSE" else "tela-THIRD_PARTY_NOTICES.txt")
            else:
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1 << 20)
    (stage / "bin/tela.version").write_text(version + "\n", encoding="utf-8")


def write_readme(stage: Path, version: str, tela: str, has_exe: bool) -> None:
    lines = [
        f"TMH3 Studio {version} 免安装版（tela {tela}）",
        "",
        "1. 解压到不含中文和空格的路径，例如 D:\\TMH3-Studio",
        "2. 双击 " + ("TMH3-Studio.exe（打不开时再用「启动 TMH3 Studio.bat」）" if has_exe else "「启动 TMH3 Studio.bat」"),
        "3. 第一次打开会进入「首次配置」：检测显卡档位、选模型目录、一键下载 INT4 模型（约 37 GB）",
        "",
        "显卡：RTX 30 / 40 / 50 系列，8 GB 及以下显存是主要支持方向；RTX 20 / GTX 16 需自行编译 tela。",
        "驱动：NVIDIA 550 及以上。内存建议 16 GB 起，模型目录与溢出目录建议放在 NVMe 固态盘。",
        "日志：.tela-studio-userdata\\backend.log",
        "",
        "许可：见 LICENSE（Source-Available Community License）与 licenses\\ 下的 tela 许可与第三方声明。",
    ]
    (stage / "使用说明.txt").write_text("\r\n".join(lines) + "\r\n", encoding="utf-8-sig")


def make_zip(stage: Path) -> Path:
    out = stage.parent / (stage.name + ".zip")
    print(f"▶ 打包 {out.name}")
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for p in sorted(stage.rglob("*")):
            if p.is_file():
                zf.write(p, Path(stage.name) / p.relative_to(stage))
    print(f"  ✓ {out}（{out.stat().st_size / 1024**2:.0f} MB）")
    return out


def main() -> None:
    # Windows 控制台默认 cp1252 / gbk，打印中文和符号会抛 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="生成 TMH3 Studio Windows 免安装包")
    ap.add_argument("--out", default=str(REPO / "dist"), help="输出目录（默认 dist/）")
    ap.add_argument("--cache", default=str(REPO / ".cache/package"), help="下载缓存目录")
    ap.add_argument("--tela-version", default="", help="默认用 engine/version.py 的 RECOMMENDED_TELA")
    ap.add_argument("--cuda", default="cu128", choices=["cu128", "cu134", ""], help="tela 的 CUDA 版本（默认 cu128，驱动 550+）")
    ap.add_argument("--tauri-exe", default="", help="Tauri 壳 exe 路径（cargo build --release 的产物）")
    ap.add_argument("--skip-tela", action="store_true", help="不下载 tela（只测结构）")
    ap.add_argument("--skip-python", action="store_true", help="不下载 Python 与依赖（只测结构）")
    ap.add_argument("--no-zip", action="store_true", help="只生成目录，不压缩")
    a = ap.parse_args()

    version, tela = app_version(), a.tela_version or recommended_tela()
    stage = Path(a.out) / f"TMH3-Studio-{version}-win-x64"
    cache = Path(a.cache)
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    stage_app(stage, tela)
    if not a.skip_python:
        stage_python(stage, cache)
    if not a.skip_tela:
        stage_tela(stage, cache, tela, a.cuda)
    has_exe = bool(a.tauri_exe)
    if has_exe:
        shutil.copy2(a.tauri_exe, stage / "TMH3-Studio.exe")
    write_readme(stage, version, tela, has_exe)
    if not a.no_zip:
        make_zip(stage)
    print("✓ 完成：", stage)


if __name__ == "__main__":
    main()
