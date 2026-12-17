# TMH3 Studio 2.0 架构说明

> 本文是重构的设计基线。原则：**推理全部交给 sfumato-ai/tela 二进制，本项目只做 UI + 编排层；最大程度复用 v1.2.0 的业务逻辑。**

## 1. 现状分析（v1.2.0）

| 部分 | 文件 | 规模 | 说明 |
|---|---|---|---|
| 后端 | `studio/app.py` | 5534 行 / 54 个路由 | 单文件：配置、环境检测、任务队列、tela 命令拼装、作品库、LLM、安装向导、MCP 管理、版本更新全部混在一起 |
| 模型扫描 | `studio/model_registry.py` | 500 行 | 模型目录扫描、safetensors 头识别、下载目录清单 |
| H3 提示词 | `studio/h3_prompt_format.py` | 326 行 | 六段式规范化、中文正文拦截、静默约束、四道校验 |
| MCP 桥接 | `studio/tela_mcp_bridge.py` | 1173 行 | 独立进程（17861），纯标准库实现 Streamable HTTP MCP，24 个工具，**通过 HTTP 调用 17860 的 REST 接口** |
| MCP（备选） | `studio/mcp_server.py` | 305 行 | FastMCP 版本，同样调用 REST |
| 前端 | `studio/static/index.html` | 7540 行 | 单文件 HTML + 内联 CSS/JS，全局变量驱动 |
| 桌面壳 | `desktop/main.js` | 204 行 | Electron 无边框窗口；启动 `bootstrap.ps1` 拉起后端 + MCP，轮询 `/api/status` 后加载页面 |

### 数据流

```
React/旧 HTML ──HTTP──▶ FastAPI(17860) ──▶ TaskManager（单 GPU 串行队列，线程）
                                            │  run_cmd(): subprocess 调 tela render …
                                            │  解析 stdout / HUD ANSI → 进度 % / 阶段
                                            ▼
                                  outputs/{images,videos,swaps}/xxx + xxx.meta.json(sidecar)
                                  outputs/batches/Bxxxx.json（队列持久化，重启恢复）
LibTV / Agent ──MCP──▶ 桥接(17861) ──HTTP──▶ 同一套 /api/*（X-Tela-Source: mcp）
日志：TaskManager.subscribers → /api/logs/stream（SSE）
```

### 配置与状态文件

| 文件 | 内容 |
|---|---|
| `studio_config.json` | 模型目录、显存策略、LLM 接口/Key/模型（明文） |
| `workflows.json` | 方案库（checkpoint + LoRA 组合 + defaults + engine 参数） |
| `../.tela-studio-userdata/ui-state.json` | 前端表单草稿（刻意放在包外） |
| `outputs/batches/*.json` | 队列与历史任务 |
| `outputs/**/*.meta.json` | 作品 sidecar：seed / steps / 模型 / 耗时 / 提示词 |

### 任务队列实现

- `TaskManager` 单例：`lock`（运行态）+ `_batch_lock`（批次态，可重入）。
- 单次生成也包装成「单条目批次」，保证本地与 MCP 触发都能在队列里看到。
- `_pump_batch()`：当前任务结束后取下一个，守住「单 GPU 串行」。
- 进度：`_parse_tela_progress()` 解析 `step i/n`、百分比、块字符进度条，单调递增写入内存（不落盘）。

### 发现的问题

1. **单体文件**：任何改动都要在 5500 行里找上下文，函数间靠模块级全局变量耦合。
2. **循环依赖**：队列调用生成 worker，worker 又调用队列单例 `TASKS.log/run_cmd`。
3. **平台 Bug**：`TELA_EXE` 在第 2720 行被重新定义为 `bin/tela.exe`，覆盖了前面按平台区分的定义。
4. **导入期副作用**：模块加载时 mkdir、子进程探测 tela 版本。
5. **接口无类型**：响应全部是 `dict[str, Any]`，前端只能靠约定。
6. **前端单文件**：7540 行全局状态，难以复用和测试。
7. LLM API Key 明文存在 `studio_config.json`（已在 .gitignore，后续可迁移到系统钥匙串）。

## 2. 目标结构

```
TMH3-Studio/
├── backend/                     Python 3.10+ / FastAPI（复用 v1.2.0 业务逻辑）
│   ├── pyproject.toml           依赖、ruff、pytest
│   ├── requirements.txt         bootstrap.ps1 安装用
│   ├── scripts/bootstrap.ps1    Windows 一键引导（找/下载 Python → 装依赖 → 拉起 MCP → 启动后端）
│   ├── tests/                   契约测试 + 假 tela 端到端测试
│   └── tmh3_studio/
│       ├── main.py              create_app()：挂路由、依赖注入、静态资源、SPA 回退
│       ├── schemas.py           兼容层：重新导出各模块的请求模型（新代码从 <模块>/schemas.py 导入）
│       ├── responses.py         高频接口响应模型（extra=allow，无损）
│       ├── core/choices.py      枚举字段 Literal 类型（规整大小写/空串，非法值 422 中文提示）
│       ├── core/                paths（根目录解析）、config（配置/方案文件）、system（GPU/CUDA/驱动/内存探测）
│       ├── engine/              tela CLI 薄封装：flags（参数拼装）、progress（进度解析）、workers（生图/视频/换人）、
│       │                        swap_prompt、doctor、model_registry、h3_prompt_format
│       ├── tasks/               manager（TASKS 门面）= batch_queue（批次队列）+ process_runner（子进程）、runner（批量执行入口）、materials（素材校验）、router
│       ├── library/             作品库、缩略图、媒体探测、sidecar 元数据、上传
│       ├── workflows/           方案库
│       ├── llm/                 AI 写提示词、看图识别、提示词润色（OpenAI 兼容）
│       ├── mcp/                 桥接进程 bridge.py（17861）、FastMCP 版、启停/自启管理
│       ├── setup/               首次配置向导、CUDA/FFmpeg 修复、模型下载、INT4 量化
│       ├── settings/            设置、UI 状态
│       ├── system/              状态、性能、缓存清理、日志 SSE
│       ├── updates/             版本检测与检查更新
│       └── legacy_static/       旧版单文件前端（过渡期挂在 /legacy/）
├── frontend/                    TypeScript + React 18 + Vite 5
│   └── src/
│       ├── api/                 client（统一错误/来源头）、endpoints（按模块）、types、openapi.d.ts（自动生成）
│       ├── hooks/               TanStack Query 封装（轮询节奏）、SSE 日志、任务完成监听
│       ├── stores/              Zustand：主题、表单草稿
│       ├── components/          布局（TopBar/Sidebar/AppShell）、通用 UI、LivePanel、作品卡片
│       ├── features/            dashboard / image / video / swap / queue / library / settings
│       └── lib/                 格式化、桌面壳抽象（shell.ts）
├── desktop-electron/            现有 Electron 壳（已改为调用 backend/scripts/bootstrap.ps1）
├── desktop-tauri/               Phase 5：Tauri 2 壳
├── legacy/studio_app_v1.2.0.py  原始单体，作为契约测试的路由基准
├── tools/split_app.py           拆分脚本（可复现 Phase 1 的机械拆分）
└── workflows.json / bin/tela.version / LICENSE
```

## 3. 关键技术决策

| 主题 | 选择 | 理由 |
|---|---|---|
| API 路径 | **保持 `/api/*` 不变** | MCP 桥接（24 个工具）、旧前端、用户脚本都依赖它；契约测试保证一个不少 |
| 拆分方式 | 脚本机械搬迁 + pyflakes 自动补 import | 业务代码逐行不变，风险最低；后续重构在新结构里逐个模块做 |
| 循环依赖 | `TASKS.batch_runner` 依赖注入 | 队列不再 import 生成 worker |
| 根目录 | `TMH3_STUDIO_ROOT` 环境变量 > 仓库根 | 桌面壳、免安装包、开发环境用同一套代码 |
| 服务端状态 | TanStack Query | 轮询、缓存、失效统一管理（性能 3s、运行中任务 1s） |
| 客户端状态 | Zustand（persist） | 主题、表单草稿，体量小、无样板代码 |
| 类型 | OpenAPI → `openapi-typescript` | 请求体与 Pydantic 模型自动一致；响应类型 Phase 1b 补 `response_model` 后同样生成 |
| 样式 | CSS 变量 + 全局样式 | 沿用旧版深色/紫色视觉；不引入 UI 框架，保持包体小 |
| 实时日志 | SSE（沿用 `/api/logs/stream`） | 后端零改动 |
| 桌面壳 | 前端只依赖 `lib/shell.ts` 接口 | Electron 与 Tauri 可互换，前端代码不分叉 |
| 过渡策略 | 未迁移页面 iframe 嵌入 `/legacy/` | 任何时刻功能都不缺，任务仍进同一队列 |

## 3.1 tela 版本适配（2026-12-08 核实）

对照 sfumato-ai/tela 源码：v0.4.37 → v0.5.1（以及到 v0.5.8）`render / refmod / serve / doctor / quantize` 五个子命令、
`usage_text` 与 render 参数键集合**完全相同**。所谓「重组」是源码层面把 `native/apps/h3/main.cpp` 拆成
`native/apps/tela/*.cpp`，以及 C ABI v3 → v4（只影响链接 libtela 的程序）。因此不维护两套命令行，而是：

| 能力 | 版本 | 处理 |
|---|---|---|
| 多段参考视频 `--ref a.mp4 --ref b.mp4[:Xmp]`（≤16） | ≥ 0.4.36 | 低于则只用第 1 段并提示 |
| 运动矢量 / rope mask 修复 | ≥ 0.5.1 | 多段视频在旧版上给出升级提示 |
| AnyFlow 2.0 四步加速 | ≥ 0.5.6 | 视频页「采样加速」可选；不用 `--preset`（它钉死主模型），按官方 preset 参数拼命令 |
| 32GB 主机文本编码器反复溢出（#190） | 0.5.9 – 0.5.17 受影响 | 提示升级到推荐版 |
| `:branch` LoRA 崩溃（#187） | 0.5.16 – 0.5.17 受影响 | INT4 主模型叠 LoRA 时提示升级 |
| Viggle Remake `--preset viggle-remake` | ≥ 0.4.37（预设一直在） | 换人页 Viggle 模式；`engine/viggle.py`；参考顺序 [原视频, 图…]，1–4 张图，不传 --frames |
| RelayVSR 超分 `--upscaler relayvsr` | 2× ≥ 0.5.19，4× ≥ 0.5.20 | 视频页「超分」可选；`engine/upscale.py` 先查 DiT + Flash VAE 再提交 |
| 中文 Windows Win32 1113（#262） | < 0.5.20 受影响 | Windows 上提示升级 |
| 视频续写 `--extend clip:N[:no-audio]` | ≥ 0.5.21 | 视频页「视频续写」；`engine/extend.py` 截原视频末尾 N 帧（带声音 39+51k，否则 5+17k）→ `--frames N+新增`、不传 `--size` → 可选 FFmpeg 拼回完整版 |
| 文本编码器常驻内存（#385） | 0.5.21 受影响，0.5.22 已修（#387） | 提示升级到推荐版 |
| 内存上限 / 溢出目录 `--ram-budget` `--spill-dir` | ≥ 0.5.18 | 设置页可选，默认不传（tela 自测内存）；`engine/lowmem.py` |
| 2B 文本编码器 `--text-encoder <2B> --plato-key <key>` | ≥ 0.5.19 | 设置页「极省内存」；缺版本 / 缺文件直接报错，不静默回退到 32B |
| `--preview linear` | ≥ 0.5.22 | 0.5.22 的 `on` 会联网下载 TAEH3（#390），改传 `linear` 保持旧版线性预览 |
| Windows WDDM 显存预留（#411） | 0.5.22 受影响（#423 修复未发版） | 只影响 ≥15 GiB 卡明显；8G 卡已有 `--vram-budget 6gb`，Windows 上给一条提示 |
| **推荐版本** | **0.5.22** | `RECOMMENDED_TELA`；render 参数相对 0.5.1 / 0.5.18 只增不减，扩展名白名单不变 |

### 显卡范围（2026-12-16 起）

主方向是 **8 GB 及以下显卡**（4 / 6 / 8 GB 细分），12–16 GB 保留一档简单规则，**>16 GB 不再单独调优和测试**（交给 tela auto）。

| 物理显存 | `--vram-budget`（自动） | 「低显存」策略 |
|---|---|---|
| ≤ 4.8 GB | 3gb | 3gb |
| ≤ 6.8 GB | 4gb | 3gb |
| ≤ 8.8 GB | 6gb | 4gb |
| ≤ 13 GB | 10gb | 6gb |
| ≤ 17.5 GB | 14gb | 10gb |
| > 17.5 GB / 未知 | 不传 | 14gb / 3gb |

默认模型：主模型与 32B 文本编码器都用 INT4（各约 11.8 / 14.7 GB），视频 VAE 解码固定 INT8；一键配齐只装 INT4 全家桶（旧的 `newbie_ms` 按 `newbie_lite` 处理）；24G+ 的 INT8 Ref2VA 与 Viggle INT8 已从模型目录移除，用户自己放的 INT8 仍可识别、可手动选。
| `--ref-tokens codec` 需 CodecOPSD `:ref` LoRA | ≥ 0.5.2 | 换人页 use_codecopsd 已自动加 |
| `--spark` | 全部 | 修正旧代码在 0.5.x 误关 |

版本来源：`tela --version`（`sfumato tela X (abi vN)`）→ `bin/tela.version` 兜底；结果缓存，`/api/engine/version?refresh=true` 重测。

## 4. 桌面壳方案（Phase 5）

**Tauri 2（已实现，`desktop-tauri/src-tauri/src/main.rs`）**：Rust 侧只做壳——用包里的 `python_embeded\python.exe -m tmh3_studio` 拉起后端（无控制台窗口，日志写 `.tela-studio-userdata/backend.log`）、轮询 `/api/health`（最多 180 秒，期间显示 `desktop-tauri/boot/` 启动页）、就绪后加载 `http://127.0.0.1:17860`；17860 上已有后端则直接复用。后端意外退出 10 分钟内自动重启最多 3 次；退出应用时 `taskkill /T` 连同 tela 子进程一起结束。单实例（`tauri-plugin-single-instance`）、托盘（显示主窗口 / 退出）、原生标题栏。
**updater 尚未接入**：`tauri-plugin-updater` 需要一对签名密钥（公钥写进配置、私钥放 GitHub Secrets），等密钥生成后再加。

**免安装包**：`tools/package_portable.py` 组装 `TMH3-Studio-<版本>-win-x64.zip`：嵌入式 Python 3.12（`pip --platform win_amd64` 交叉安装依赖，任意系统可打包）+ tela 推荐版本（cu128，SHA256 校验）+ 后端 + 前端 dist + Tauri exe。CI：`.github/workflows/package-windows.yml`（Linux 跑测试 → Windows 编壳、打包、冒烟测试嵌入式 Python 能起后端 → 上传产物；`v*` 标签自动发 Release）。
预期：安装包从 Electron 的 ~150MB 壳降到 ~10MB，常驻内存从 ~250MB 降到 ~60MB（WebView2 系统共享）。

**风险与回退**：tela + CUDA 运行库本身 1GB+，壳体积占比有限；若 WebView2 在用户机器上缺失或渲染异常，继续使用 `desktop-electron/`（已适配新目录）。
