import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# 假的 tela CLI：模拟 render 的进度输出并写出成品文件，用来端到端验证「编排层」
FAKE_TELA = """#!/usr/bin/env python3
# 假 tela：按 bin/fake_version.txt 模拟 0.4.x（abi v3）或 0.5.x（abi v4）的 CLI 外观。
# 0.4.37 与 0.5.1 的子命令和参数完全相同；差异只在版本串 / ABI，以及 <0.4.36 不支持多段参考视频。
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
try:
    ver = open(os.path.join(here, "fake_version.txt")).read().strip()
except OSError:
    ver = "0.5.1"
nums = tuple(int(x) for x in ver.split("."))
abi = 4 if nums >= (0, 5, 0) else 3
USAGE = "usage: tela render [--ref <path>[:<size>] ...] [--first-frame <path>] [--last-frame <path>] --prompt <text|@file> [--audio forced|generate|none|<path>] [--frames <n>] [--preview <auto|on|off>] [-o out]"
args = sys.argv[1:]
if not args:
    print("tela: the command is `render`, `refmod`, `serve`, `doctor`, or `quantize`", file=sys.stderr); sys.exit(1)
if args[0] in ("--version", "-V", "version"):
    print(f"sfumato tela {ver} (abi v{abi})"); sys.exit(0)
if args[0] in ("--help", "-h", "help") or (args[0] == "render" and "--help" in args):
    print(f"sfumato tela {ver} (abi v{abi})"); print(USAGE); sys.exit(0)
if args[0] == "doctor":
    print(json.dumps({"version": ver, "abi": abi, "gpus": []})); sys.exit(0)
if args[0] == "render":
    refs = [args[i + 1] for i, a in enumerate(args) if a == "--ref"]
    videos = [r for r in refs if r.split(":")[0].lower().endswith((".mp4", ".mov", ".mkv", ".webm", ".avi"))]
    json.dump({"version": ver, "argv": args, "refs": refs}, open(os.path.join(here, "last_render.json"), "w"))
    if len(videos) > 1 and nums < (0, 4, 36):
        print("tela: only one reference video is supported", file=sys.stderr); sys.exit(1)
    if len(videos) > 16:
        print("tela: at most 16 reference videos", file=sys.stderr); sys.exit(1)
    out = args[args.index("-o") + 1]
    if "--extend" in args:
        # 0.5.21 起才有 --extend；锁定段须 5+17k 帧（带声音 39+51k），与 tela PR #327 的校验一致
        if nums < (0, 5, 21):
            print("tela: unknown option '--extend'", file=sys.stderr); sys.exit(2)
        spec = args[args.index("--extend") + 1].split(":")
        clip, n, no_audio = spec[0], int(spec[1]), "no-audio" in spec[2:]
        ok = (n - 5) % 17 == 0 if no_audio else (n >= 39 and (n - 39) % 51 == 0)
        if not os.path.isfile(clip) or not ok:
            print(f"tela: --extend: locked length {n} is not on the grid; pass :soft", file=sys.stderr); sys.exit(1)
        frames = int(args[args.index("--frames") + 1])
        if "--size" in args or frames <= n:
            print("tela: fake --extend expects inherited geometry and frames > anchor", file=sys.stderr); sys.exit(1)
        import shutil, subprocess
        ff, fp = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if ff and fp:
            wh = subprocess.run([fp, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                 "-of", "csv=p=0:s=x", clip], capture_output=True, text=True).stdout.strip() or "320x192"
            w, h = (int(x) // 32 * 32 for x in wh.split("x"))
            cmd = [ff, "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate=24"]
            if args[args.index("--audio") + 1] != "none":
                cmd += ["-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000", "-c:a", "aac"]
            cmd += ["-frames:v", str(frames), "-t", f"{frames / 24:.3f}"]
            subprocess.run(cmd + ["-pix_fmt", "yuv420p", "-c:v", "libx264", out], check=True)
            for i in range(1, 7):
                print(f"step {i}/6", flush=True)
            print("done 6/6", flush=True); sys.exit(0)
    for i in range(1, 7):
        print(f"step {i}/6", flush=True); time.sleep(0.02)
    open(out, "wb").write(b"\\x89PNG\\r\\n\\x1a\\n" + b"0" * 64)
    print("done 6/6", flush=True); sys.exit(0)
print("tela: unknown command", args, file=sys.stderr); sys.exit(2)
"""


def pytest_configure(config):
    # 用临时 Tela 根目录运行：不依赖真实 tela 二进制 / GPU / 模型
    tmp = Path(os.environ.get("PYTEST_TELA_ROOT", "/tmp/tmh3-studio-test-root"))
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / "bin").mkdir(parents=True)
    fake = tmp / "bin" / "tela"
    fake.write_text(FAKE_TELA, encoding="utf-8")
    fake.chmod(0o755)
    (tmp / "bin" / "fake_version.txt").write_text("0.5.1", encoding="utf-8")
    (tmp / "models").mkdir()
    (tmp / "workflows.json").write_text(
        json.dumps({"version": 1, "workflows": {"demo": {"label": "演示", "kind": "image", "checkpoint": "x.safetensors",
                                                         "loras": [], "defaults": {"steps": 6}, "engine": {}}}},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    os.environ["TMH3_STUDIO_ROOT"] = str(tmp)
    os.environ["TMH3_FRONTEND_DIST"] = str(tmp / "no-frontend")
    os.environ.setdefault("TMH3_MCP_AUTOSPAWN", "0")  # 测试里不真去拉 MCP 桥接


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from tmh3_studio.main import app

    with TestClient(app) as c:
        yield c
