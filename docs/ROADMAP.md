# 重构路线图

状态：✅ 完成　🚧 进行中　⬜ 未开始

## Phase 1：后端整理 + API 规范化
- ✅ 1a 拆分 `app.py` → `backend/tmh3_studio/` 30 个模块（业务代码逐行保留，`tools/split_app.py` 可复现）
- ✅ 1a 消除「队列 ↔ worker」循环依赖（`TASKS.batch_runner` 注入）
- ✅ 1a 修复 `TELA_EXE` 被 Windows 专用路径覆盖的问题
- ✅ 1a `create_app()` 工厂 + lifespan 替代 `on_event`；`/api/health` 轻量探针；CORS 仅放行 Vite/Tauri 开发源
- ✅ 1a 根目录可配置（`TMH3_STUDIO_ROOT`）；bootstrap.ps1 / mcp-autostart.ps1 / MCP 桥接路径适配新结构
- ✅ 1a 测试：54 个旧路由契约测试 + 假 tela CLI 端到端（提交 → 队列 → 产物落盘 → sidecar → 历史）
- ✅ 1b 为高频接口补 `response_model`（status / task / batch / library / workflows / performance / engine/version），前端响应类型改为自动生成；无损（extra=allow + exclude_unset，测试逐字段比对）（2026-12-14）
- ✅ 1b `_` 前缀的跨模块函数改为公开命名（53 个，旧名保留别名）；`TaskManager` 拆为 `BatchQueue`（批次，tasks/batch_queue.py）+ `ProcessRunner`（子进程，tasks/process_runner.py），`TASKS` 单例与旧方法名不变（2026-12-17）
- ✅ 1b 导入期副作用移出：建目录改为 `ensure_runtime_dirs()` 在 `create_app()` 调用，`main.app` 首次访问才创建，tela 版本探测在 lifespan 后台预热（2026-12-14）
- ✅ 1b `schemas.py` 按模块拆分（setup / settings / llm / tasks / library / workflows 各自的 schemas.py，旧路径保留兼容层）；21 个枚举字段改为 `Literal`（2026-12-14）

## Phase 2：React 前端基础框架
- ✅ Vite + React 18 + TS strict，路由、TanStack Query、Zustand
- ✅ 布局：顶栏（GPU/环境状态、CPU/显存/内存性能条、缓存清理、卸载模型、主题）+ 侧边栏（队列角标）
- ✅ 统一 API 客户端（`X-Tela-Source: local`、中文错误）、OpenAPI 生成请求类型
- ✅ 桌面壳抽象 `lib/shell.ts`（Electron 窗口按钮已接通）
- ✅ 未迁移页面通过 `/legacy/` 嵌入，过渡期零功能缺口

## Phase 3：核心功能迁移
- ✅ 图片生成（提示词、模板、比例、清晰度、1~9 张参考图 + `<Picture N>` 插入、方案、步数/种子、AI 写提示词、实时进度/日志、成片预览）
- ✅ 任务队列（当前队列 + 历史批次、搜索/筛选/分页、停止/重新生成/删除、MCP/本地来源标识）
- ✅ 作品库（按日期分组、无限滚动、详情弹窗含完整参数、键盘左右切换、删除）
- ✅ 视频生成（文生/单图、Ref2VA 多参：图片 ≤12 + 参考视频 ≤16 段（上传/拖拽排序/删除/逐段分辨率）+ 音频、FL2VA 首尾帧、8 画幅、360p–1080p、3–20 秒、四种音轨、AI 写提示词、主模型选择）（2026-12-08）
  - ✅ 推荐 tela 0.5.18 + 视频页参数兼容核对（0.5.18 CLI 与 0.5.1 兼容）；⚡ AnyFlow 2.0 四步加速可选项（tela ≥ 0.5.6）（2026-12-11）
- ✅ tela 版本适配：`engine/version.py` 探测版本 + ABI，按版本给能力表；0.4.x / 0.5.x 同一套 CLI；新增 `GET /api/engine/version`（2026-12-08）
  - ✅ 推荐 tela 改为 0.5.20；🔍 RelayVSR 2× / 4× 可选超分（2026-12-13）
  - ✅ 🎞 视频续写（tela ≥ 0.5.21 的 `--extend`）：从作品库选或上传一段视频，接着结尾往下拍，可拼回完整版；低版本灰掉（2026-12-15）
  - ✅ 方向调整：主攻 8G 以内显卡（2026-12-16）。推荐 tela 升 0.5.22；显存 4/6/8 GB 分档；内存上限 + 溢出目录；2B 文本编码器 + Plato Key「极省内存」；默认 INT4 主模型与 INT4 文本编码器；移除 >16G 专用分支、24G+ 模型条目与对应测试
- ✅ 视频换人（角色/原视频、风格、三视图、试片/全长、音轨、AI 识别角色、提示词预览、原片对比）（2026-12-13）
  - ✅ 两种模式：Ref2VA 换人（原链路）+ **Viggle Remake**（`--preset viggle-remake`，换未打码原视频、不串发型和衣服；需单独的 viggle_remake_swap 主模型 21 GB INT8 / 11.78 GB INT4）
- ✅ 图像编辑子模式（原图 `<Picture 1>` + 参考图 ≤8、画幅跟随原图）、`@` 素材提及（图片生成 / 图像编辑 / 视频多参）（2026-12-17，alpha.2）
- ✅ 表单草稿同步到 `/api/ui-state`（图片 / 视频 / 换人，防抖 1 秒，`tmh3_v2_drafts` 键）（2026-12-17，alpha.2）

## Phase 4：MCP + AI 辅助 + 设置中心
- ✅（基础）设置：常用、AI 识别（测试连接）、MCP 状态/重启/停止/复制地址、版本
- ✅ 方案库编辑器（设置 → 方案库：四类业务分组、新建 / 编辑 / 复制 MCP 调用 / 删除，停手 0.8 秒自动保存，未知字段保留；新方案名即 MCP 调用名，后端校验）（2026-12-17，alpha.3）
- ✅ 首次配置向导 `/setup`（2026-12-17）：① 硬件检测（`GET /api/setup/hardware`：显卡支持情况、4/6/8/12/16G 档位与实际 `--vram-budget`、内存、tela 版本、CUDA/FFmpeg、磁盘空间）② 模型目录（全新下载 INT4 全家桶 / 关联 ComfyUI，可勾选 2B 极省内存）③ 下载与环境补齐（实时日志）④ 完成；按档位把视频默认分辨率 / 时长压到建议值、超分关闭；未配置时自动进入，设置页可重新运行；视频页超出建议时提示
- ✅ MCP：随应用启动（默认开，17861 已在监听就跳过）、Windows 开机自启开关（修正 ps1 路径）、日志查看器（`GET /api/mcp/log`，行数 / 自动刷新 / 只看错误 / 复制）；本机探测不走系统代理（2026-12-17，alpha.3）
- ⬜ MCP 桥接改为在后端进程内挂载（可选，减少一个常驻进程）

## Phase 5：桌面打包
- ✅ Electron 壳适配新目录（过渡）
- ✅ Tauri 2 壳（`desktop-tauri/`）：后端守护（意外退出自动重启）、`/api/health` 健康检查 + 启动页、单实例、托盘；CI 在 Windows 上编译通过（2026-12-17）
- ⬜ Tauri updater：需要先生成签名密钥（公钥进配置、私钥进 GitHub Secrets）
- ✅ 免安装 zip 打包：`tools/package_portable.py`（嵌入式 Python 3.12 + 依赖、tela 推荐版本 cu128 含 CUDA 12 DLL 并校验 SHA256、后端、前端 dist、Tauri exe）；CI `package-windows`：Linux 测试 → Windows 编壳 / 打包 / 冒烟测试 → 产物 617 MB；推 `v*` 标签自动发 Release（2026-12-17）
