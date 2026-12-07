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
import sys, time
args = sys.argv[1:]
if not args or args[0] in ("--version", "version"):
    print("tela 0.4.37"); sys.exit(0)
if args[0] == "render" and "--help" in args:
    print("--preview --ref --audio --frames"); sys.exit(0)
if args[0] == "render":
    out = args[args.index("-o") + 1]
    for i in range(1, 7):
        print(f"step {i}/6", flush=True); time.sleep(0.02)
    open(out, "wb").write(b"\\x89PNG\\r\\n\\x1a\\n" + b"0" * 64)
    print("done 6/6", flush=True); sys.exit(0)
print("unknown", args); sys.exit(2)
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
    (tmp / "models").mkdir()
    (tmp / "workflows.json").write_text(
        json.dumps({"version": 1, "workflows": {"demo": {"label": "演示", "kind": "image", "checkpoint": "x.safetensors",
                                                         "loras": [], "defaults": {"steps": 6}, "engine": {}}}},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    os.environ["TMH3_STUDIO_ROOT"] = str(tmp)
    os.environ["TMH3_FRONTEND_DIST"] = str(tmp / "no-frontend")


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from tmh3_studio.main import app

    with TestClient(app) as c:
        yield c
