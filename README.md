<p align="center"><img src="docs/brand/banner-dark.png" alt="TMH3 Studio" width="720"></p>

# TMH3-Studio

> 原名 Tela - MiniMax H3 - Studio，2.0 起更名为 **TMH3-Studio**。

纯本地运行的 AI 视频 / 图片创作中台：把 [sfumato-ai/tela](https://github.com/sfumato-ai/tela)（MiniMax-H3 推理 CLI）包装成图形界面。
**推理全部由 tela 二进制完成，本项目只做 UI + 编排层。**

> 2.0 是对 [hb88888888/Tela-MinimaxH3-Studio](https://github.com/hb88888888/Tela-MinimaxH3-Studio) v1.2.0 的架构重构：
> 后端拆分为模块化 FastAPI 包，前端用 TypeScript + React + Vite 重写，桌面壳计划迁移到 Tauri 2。
> 前端界面最初来自 [panxxpan/Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)。非官方第三方项目，与 Sfumato AI、MiniMax 无关联。

- 架构与决策：[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
- 进度：[docs/ROADMAP.md](docs/ROADMAP.md)
- 品牌素材：[docs/brand/](docs/brand/)（应用图标、横幅、单色标）

## 目录

```
backend/            FastAPI 后端（tmh3_studio 包）
frontend/           React + Vite 前端
desktop-electron/   Electron 桌面壳（过渡）
bin/                放 tela(.exe) 与 CUDA 运行库（自行从 tela Releases 获取）
workflows.json      方案库
```

## 开发

```bash
# 后端（Python 3.10+）
cd backend
pip install -e ".[dev,download]"
python -m tmh3_studio            # http://127.0.0.1:17860 ，接口文档 /docs
pytest                           # 契约测试 + 假 tela 端到端测试

# 前端（Node 20+）
cd frontend
npm install
npm run dev                      # http://127.0.0.1:5173 ，/api 自动代理到 17860
npm run build                    # 产物 frontend/dist，由后端在 / 直接服务
npm run gen:api                  # 后端运行时，按 OpenAPI 重新生成请求类型
```

常用环境变量：

| 变量 | 作用 |
|---|---|
| `TMH3_STUDIO_ROOT` | Tela 根目录（含 `bin/`、`outputs/`、`workflows.json`），默认仓库根 |
| `TMH3_STUDIO_PORT` | 固定端口（桌面壳用），默认自动从 17860 起找空闲端口 |
| `TMH3_FRONTEND_DIST` | 前端构建目录，默认 `frontend/dist` |
| `TELA_NO_BROWSER=1` | 不自动打开浏览器窗口 |

## Windows 使用

把 tela 官方包里的 `bin/`、`assets/`、`presets/` 放到仓库根，先 `cd frontend && npm run build`，然后双击 `start-tmh3-studio.bat`。
引导脚本会寻找（或自动下载）Python、安装依赖、拉起 MCP 桥接（17861）并打开中台（17860）。

## 兼容性

- 所有 `/api/*` 路径与 v1.2.0 完全一致，MCP 桥接的 24 个工具、LibTV 等外部客户端无需任何修改。
- `outputs/`、`studio_config.json`、`workflows.json` 格式不变，旧版作品与历史任务直接可见。
- 尚未迁移到新界面的页面（视频生成、视频换人、部分设置）在过渡期嵌入旧版界面（`/legacy/`），功能完整可用。

## 许可

[Source-Available Community License v1.0](./LICENSE)。再分发请保留协议并注明改动（本次改动见 docs/ 与提交历史）。
