# -*- coding: utf-8 -*-
"""FastAPI 应用工厂与启动入口。

- 所有 REST 路径保持与旧版 `/api/*` 完全一致：MCP 桥接、旧前端、外部脚本零改动。
- 新 React 前端（frontend/dist）挂在 `/`，旧单文件前端过渡期挂在 `/legacy/`。
- 队列与生成 worker 的依赖在这里注入，消除循环 import。
"""
from __future__ import annotations

import os
import socket
import subprocess
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from tela_studio import __version__
from tela_studio.core.paths import FRONTEND_DIST_DIR, LEGACY_STATIC_DIR, OUTPUT_DIR
from tela_studio.library import router as library_router
from tela_studio.llm import router as llm_router
from tela_studio.mcp import router as mcp_router
from tela_studio.settings import router as settings_router
from tela_studio.setup import router as setup_router
from tela_studio.system import router as system_router
from tela_studio.tasks import router as tasks_router
from tela_studio.tasks.manager import TASKS
from tela_studio.tasks.runner import run_batch_generation
from tela_studio.updates import router as updates_router
from tela_studio.workflows import router as workflows_router

DEFAULT_PORT = 17860

# 开发期 Vite（5173）与 Tauri webview 的来源；生产环境前端与 API 同源，不依赖 CORS。
_DEV_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
]


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # 旧版用 @app.on_event("startup")：载入历史批次 + 预热缩略图（后台线程，不阻塞启动）
    library_router.prewarm_gallery_thumbs()
    yield


def create_app() -> FastAPI:
    TASKS.batch_runner = run_batch_generation

    app = FastAPI(title="Tela 创作中台", version=__version__, lifespan=_lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_DEV_ORIGINS,
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # tags 只影响 /docs 分组展示；路径保持旧版 /api/* 不变（MCP 桥接依赖）
    for tag, r in (
        ("system", system_router), ("tasks", tasks_router), ("library", library_router),
        ("workflows", workflows_router), ("llm", llm_router), ("settings", settings_router),
        ("setup", setup_router), ("mcp", mcp_router), ("updates", updates_router),
    ):
        app.include_router(r.router, tags=[tag])

    @app.get("/api/health", tags=["system"])
    def api_health() -> dict[str, object]:
        """轻量存活探针：桌面壳启动时轮询，不触发 GPU / tela doctor 探测。"""
        return {"ok": True, "version": __version__}

    app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")
    if LEGACY_STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(LEGACY_STATIC_DIR)), name="static")
        app.mount("/legacy", StaticFiles(directory=str(LEGACY_STATIC_DIR), html=True), name="legacy")

    _mount_frontend(app)
    return app


def _mount_frontend(app: FastAPI) -> None:
    """生产模式：服务 React 构建产物，并对前端路由做 SPA 回退。"""
    dist = Path(FRONTEND_DIST_DIR)
    index = dist / "index.html"
    if (dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index_page():
        if index.is_file():
            return FileResponse(index)
        legacy = LEGACY_STATIC_DIR / "index.html"
        if legacy.is_file():
            return FileResponse(legacy)
        return JSONResponse({"detail": "前端尚未构建：请在 frontend/ 下运行 npm run build"}, status_code=503)

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path.startswith(("api/", "outputs/", "legacy/", "static/", "assets/")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        target = dist / full_path
        if target.is_file() and dist in target.resolve().parents:
            return FileResponse(target)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse({"detail": "Not Found"}, status_code=404)


app = create_app()


# ==============================================================================
# 独立启动（无桌面壳时）：找空闲端口 + 以 app 模式打开浏览器
# ==============================================================================
def _find_free_port(preferred: int = DEFAULT_PORT) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return preferred


def _open_app_window(url: str) -> None:
    time.sleep(1.2)
    if os.name == "nt":
        candidates = [
            Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Microsoft\Edge\Application\msedge.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / r"Google\Chrome\Application\chrome.exe",
            Path(os.environ.get("LOCALAPPDATA", "")) / r"Google\Chrome\Application\chrome.exe",
        ]
        for b in candidates:
            if b.is_file():
                try:
                    subprocess.Popen([str(b), f"--app={url}", "--window-size=1360,900"])
                    return
                except OSError:
                    pass
    webbrowser.open(url)


def main() -> None:
    import uvicorn

    # 桌面壳固定端口（TELA_STUDIO_PORT），单实例；独立运行时自动找空闲端口
    fixed = os.environ.get("TELA_STUDIO_PORT", "").strip()
    port = int(fixed) if fixed.isdigit() else _find_free_port(DEFAULT_PORT)
    url = f"http://127.0.0.1:{port}"
    print("\n========================================================")
    print(f"  Tela 创作中台已启动：{url}")
    print("  (请保持此后台黑框开启，关闭界面窗口即可退出使用)")
    print("========================================================\n")
    if os.environ.get("TELA_NO_BROWSER") != "1":
        threading.Thread(target=_open_app_window, args=(url,), daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
