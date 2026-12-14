"""Phase 1b：import 任何模块都不应在磁盘上建目录 / 起子进程；运行期目录只在 create_app() 时创建。"""
import os
import subprocess
import sys
import textwrap
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _run(code: str, root: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "TMH3_STUDIO_ROOT": str(root), "PYTHONPATH": str(BACKEND)}
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], env=env,
                          capture_output=True, text=True, timeout=120)


def test_importing_all_modules_creates_nothing(tmp_path):
    root = tmp_path / "fresh-root"
    root.mkdir()
    r = _run("""
        import pkgutil, importlib, tmh3_studio
        for m in pkgutil.walk_packages(tmh3_studio.__path__, "tmh3_studio."):
            if m.name.endswith("__main__") or ".mcp.fastmcp_server" in m.name:
                continue
            importlib.import_module(m.name)
        import tmh3_studio.main  # 不访问 .app，不应创建应用
        assert tmh3_studio.main._APP is None
        print("OK")
    """, root)
    assert r.returncode == 0, r.stderr
    assert "OK" in r.stdout
    assert sorted(p.name for p in root.iterdir()) == []


def test_create_app_creates_runtime_dirs(tmp_path):
    root = tmp_path / "fresh-root"
    root.mkdir()
    r = _run("""
        from tmh3_studio.main import app  # 首次访问 app 才走 create_app()
        from tmh3_studio.main import get_app
        assert app is get_app()
        print("OK")
    """, root)
    assert r.returncode == 0, r.stderr
    for sub in ("images", "videos", "swaps", "uploads", "cache", ".thumbs"):
        assert (root / "outputs" / sub).is_dir(), sub
    assert (root / "bin").is_dir()
