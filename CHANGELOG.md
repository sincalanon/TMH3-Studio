# Changelog

本项目所有重要改动都会记录在此文件。
格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。

> **并行开发维护约定（给所有参与开发的对话 / 协作者）**
>
> 1. 每完成一个功能或修复，**立即**在下方 `## [Unreleased]` 的对应分类追加一行，写明影响范围。
> 2. 同时提交规范 commit message：`feat:` 新功能 / `fix:` 修复 / `perf:` 性能 / `refactor:` 重构 / `docs:` 文档 / `chore:` 运维。
> 3. 发版时把 `[Unreleased]` 的内容整体搬进新版本段、补日期与对比链接，然后清空 `[Unreleased]`。
> 4. **改动事实以 `git log <上个tag>..HEAD --oneline` 为准**，对话日志只用于补充「为什么改」；不要靠翻对话来合并发布内容。
> 5. 发版必须同步创建 GitHub Release，把该版本段落作为 Release notes（项目强制规则）。

---

## [Unreleased]

> 新改动追加在这里（按 Added / Changed / Fixed / Removed 分类，每条一行）。

## [2.0.0-alpha.3] - 2026-12-17

### Added
- 设置 → 方案库：按「生图 / 文生·首帧图 / 多参组合 / 首尾帧」四类分组，新建、编辑、复制 MCP 调用代码、删除；编辑停手 0.8 秒自动保存，表单不认识的字段（如 `defaults.aspect`、`engine.vram_budget`）原样保留
- 设置 → MCP：「随 TMH3 Studio 一起启动」（默认开，新配置项 `mcp_with_app`；17861 已在监听就不重复拉起；跟着后端进程一起退出）、Windows 开机自启开关、桥接日志查看器（新接口 `GET /api/mcp/log?lines=`：最近 100~1000 行、自动刷新、只看错误、复制、打开所在文件夹）
- `GET /api/mcp/autostart` 新增 `supported`；`/api/mcp/status` 新增 `with_app`

### Changed
- `POST /api/workflows/save`：新建方案的名字（即 MCP 调用名）只许英文 / 数字 / 下划线 / 短横线，`kind` 只许 image / video / swap；已存在的旧名字照旧可覆盖保存
- 后端不在 17860 时（自动找的空闲端口或 `TMH3_STUDIO_PORT`），拉起 / 重启 MCP 桥接会带上 `--backend` 指向实际端口

### Fixed
- 开机自启脚本 `mcp-autostart.ps1` 拼错桥接路径（2.0 目录结构下会找 `backend\tmh3_studio\backend\...`），开机自启一直不生效
- 开着系统全局代理（Clash 等）时，MCP 状态误报「已断开」、桥接调后端失败：本机 127.0.0.1 请求改为不读系统代理

## [2.0.0-alpha.2] - 2026-12-17

### Added
- 图片页「✏️ 图像编辑」子模式：原图固定 `<Picture 1>` + 最多 8 张参考图（`<Picture 2..9>`），快捷句，画幅默认跟随原图（就近取 9:16 / 3:4 / 1:1 / 16:9）；仍走 `/api/generate/image`（`ref_images = [原图, ...参考图]`），重绘式编辑、不支持局部涂抹
- 「@ 素材提及」：图片生成、图像编辑、视频多参的提示词框输入 `@` 唤起素材列表（跟随光标、↑↓ 选择、Enter/Tab 插入、Esc 关闭、可按名字过滤），点缩略图也插到光标处（`components/ui/MentionTextarea.tsx`）
- 表单草稿同步到后端 `/api/ui-state`（`lib/uiStateSync.ts`）：图片 / 视频 / 换人三页的草稿防抖 1 秒落盘，关掉应用或重启桌面壳后接着填；写在 `tmh3_v2_drafts` 键下，旧版页面的缓存键原样保留

## [2.0.0-alpha.1] - 2026-12-17

首个公开预发布（Windows 免安装包）。

- 项目更名：Tela-MinimaxH3-Studio → **TMH3-Studio**；Python 包 `tela_studio` → `tmh3_studio`；环境变量改为 `TMH3_STUDIO_*`（仍兼容 `TELA_STUDIO_ROOT`）
- 新品牌：应用图标（金橙光纤播放键）、README 横幅、界面主色改为品牌金橙
- 后端拆分为模块化 FastAPI 包；前端用 TypeScript + React + Vite 重写（图片生成 / 队列 / 作品库 / 设置已迁移）
- 所有 `/api/*` 路径与 MCP 工具名（`tela_*`）保持不变

### Added
- Tauri 2 桌面壳（`desktop-tauri/`）：拉起并守护嵌入式 Python 后端、健康检查启动页、单实例、托盘；Windows 免安装打包脚本 `tools/package_portable.py` 与 CI `package-windows`（测试 → 编壳 → 打包 → 冒烟测试 → 产物 / Release）
- 首次配置向导（`/setup`）：硬件检测 → 模型目录（全新下载 / 关联 ComfyUI）→ 下载与环境补齐 → 完成；新接口 `GET /api/setup/hardware`（显卡支持、显存档位、实际显存上限、推荐模型、视频建议上限、警告），`POST /api/settings` 新增 `onboarding_done`；视频页超出档位建议时提示（`tests/test_setup_wizard.py`，假 4/6/8/12/16/24 GB 卡）
- 设置页「内存上限」（`--ram-budget`，tela ≥ 0.5.18）与「溢出目录」（`--spill-dir`）：16 GB 内存的电脑也能把放不下的权重从 NVMe 流式读取；默认不传
- 设置页「文本编码器 → 极省内存」：Qwen3-VL 2B + Plato Key（`--text-encoder` + `--plato-key`，tela ≥ 0.5.19）；模型管家新增「Qwen3-VL 2B 文本编码器」「Plato Key 2B」；缺版本或缺文件时直接报错
- 模型管家新增「Qwen3-VL 32B 文本编码器 INT4」（14.7 GB），并作为一键配齐默认；`/api/status` 的 `models.plato_ready`
- `POST /api/settings` 新增 `ram_budget`、`spill_dir`、`text_encoder_mode`；`GET /api/engine/version` 新增 `ram_budget`、`plato_key`、`preview_linear`、`wddm_vram_floor`
- 测试：`tests/test_low_vram.py`（显存分档、参数门槛、设置往返、一键配齐映射、假 tela 端到端）
- 视频页新增「🎞 视频续写」（需 tela ≥ 0.5.21 的 `--extend`）：从作品库挑一段已有视频或上传一段，写续写描述、选新增时长，接着它的结尾继续生成，画面和声音无缝衔接。默认取原视频最后 39 帧（约 1.6 秒）作衔接段（可选 90 / 141 帧），画幅分辨率沿用原视频；生成后默认用 FFmpeg 拼成「原视频 + 续写」完整版（续写段单独保留）。tela 低于 0.5.21 时按钮灰掉并提示升级，接口返回 400。`/api/generate/video` 新增 `video_submode=extend` 与 `extend_video / extend_anchor_frames / extend_keep_audio / extend_join` 字段，其余模式行为不变；MCP `tela_generate_video` 同步新增可选参数
- `GET /api/engine/version` 新增 `extend`、`oneshot_text_resident` 两个字段；tela 0.5.21 时提示其已知问题 #385（单次出片文本编码器约 15 GB 常驻内存，32 GB 及以下内存可能变慢）。推荐版本仍为 0.5.20
- 视频生成页（React）：多参模式支持多段参考视频（≤16 段，tela ≥ 0.4.36），可上传 / 拖拽或 ↑↓ 排序 / 删除，每段可单独设送入分辨率（`--ref clip.mp4:0.23mp`），顺序即 `<Video N>` 编号
- `VideoGenReq.ref_items_mp`（可选，与 `ref_items` 等长）；新接口 `GET /api/engine/version`（tela 版本 / ABI / 能力）
- `engine/version.py`、`engine/refs.py`：按检测到的 tela 版本选择能力；假 tela 支持 0.4.x / 0.5.x 两种外观
- 视频页「采样加速」可选项：⚡ NVIDIA AnyFlow 2.0 四步（tela ≥ 0.5.6）。纯文生 / 首尾帧用 t2va LoRA，单图 / 多参用 ref2va LoRA；自动 euler · cfg 1.0 · shift 12/3 · 4 步（可改 6 / 8 步）；INT8/BF16 主模型 `:fold`，INT4/NVFP4 主模型 `:branch`。`VideoGenReq.accel`（`auto` | `anyflow2`），MCP `tela_generate_video` 同步新增可选 `accel`
- 视频页「超分」可选项：关闭 / 🔍 2× / 🔍 4×（tela RelayVSR，`--upscaler relayvsr-x2|x4`，2× 需 ≥ 0.5.19、4× 需 ≥ 0.5.20），生成后同进程放大、保留帧率与音轨，可与 AnyFlow 同时用。`VideoGenReq.upscale`（`off` | `x2` | `x4`），MCP `tela_generate_video` 同步新增可选 `upscale`；`/api/status` 的 models 新增 `available_upscales`
- 视频换人页（React，替换旧版 iframe）：两种模式——🎭 Ref2VA 换人（原链路：原脸柔化、原视频精细度、方案 / LoRA、CodecOPSD）与 ✨ Viggle Remake（`tela render --preset viggle-remake`，换未打码的原视频、不串发型和衣服；参考顺序 [原视频:0.28mp, 角色图…]，最多 4 张图，可选 `--pins` 锁定关键帧、0.57MP 清晰档；单次最长 9.4 秒）。角色图 / 原视频 AI 识别、三视图、5 秒试片 / 全长、音轨、最终提示词预览（可手动编辑）、原片对比
- `SwapGenReq` 新增 `swap_engine`（`ref2va` | `viggle`）/ `pin_frame` / `viggle_mp`；MCP `tela_generate_swap`、`tela_swap_video` 同步新增；新接口 `POST /api/swap/preview-prompt`（复用服务端提示词拼装，与提交时一致）
- `engine/viggle.py`：Viggle 主模型自动选择（显存 ≥ 24 GB 用 INT8，否则 INT4；NVFP4 只手动选）、量化参数、六段式提示词（按官方 PROMPTING.md 写成「目标视频的样子」）
- 模型管家新增「Viggle Remake 换人模型」INT8（21 GB，Viggle/Viggle-Remake，魔搭优先）与 INT4（11.78 GB，sfumato-ai/Viggle-Remake-INT4）；`/api/status` 的 models 新增 `available_viggle` / `ready_for_viggle`
- 模型管家新增 RelayVSR 2× / 4× 超分模型与 Flash VAE 共 4 项（Comfy-Org/RelayVSR，Apache-2.0，魔搭优先、HF-Mirror 兜底）
- 模型管家新增两个可选 LoRA：`anyflow2_h3_ref2va_33b_4step_bf16` / `anyflow2_h3_t2va_33b_4step_bf16`（各约 2.8 GB，Apache-2.0，HF `sfumato-ai/AnyFlow2-H3-safetensors`）

### Changed
- Phase 1b 收尾：`TaskManager` 拆成 `ProcessRunner`（子进程、日志、HUD、取消）与 `BatchQueue`（批次、编号、落盘、重试、pump），`tasks/manager.py` 只剩合体与 `start_task`；53 个跨模块 `_` 函数和队列方法改为公开名，旧名全部保留为别名（`tests/test_phase1b_split.py` 逐一核对）
- 项目主方向改为 8 GB 及以下显卡：显存自动分档 4G→3gb、6G→4gb、8G→6gb（「低显存」再降一档），>16 GB 交给 tela auto
- 推荐 tela 版本改为 **0.5.22**（#387 修复 0.5.21 的文本编码器常驻内存 #385）；Windows 上提示 0.5.22 已知问题 #411
- tela ≥ 0.5.22 时预览改传 `--preview linear`（0.5.22 的 `on` 会联网下载 TAEH3 预览解码器）
- 自动选主模型时同角色优先 INT4；Viggle 自动一律先选 INT4；一键配齐的 `auto` / `newbie_ms` 都装 INT4 全家桶
- 视频 VAE 解码固定 INT8（删除「画质优先 + ≥20 GB 显存」关掉 INT8 VAE 的分支）
- 导入期不再有副作用：`import tmh3_studio.*` 不会再在磁盘上建 `bin/`、`outputs/*`；改为 `create_app()` 时统一创建。`tmh3_studio.main.app` 改为首次访问才创建（`from tmh3_studio.main import app` 与 `uvicorn tmh3_studio.main:app` 照常可用）。tela 版本探测在启动时后台预热，首次打开状态接口不用再等
- 请求模型按模块拆分到 `setup/ settings/ llm/ tasks/ library/ workflows/` 各自的 `schemas.py`，`tmh3_studio.schemas` 保留为兼容层
- 21 个枚举字段改为 `Literal`（画幅、像素档位、视频子模式、音频模式、换人引擎、打码方式、角色类型、提示词风格、时长模式、加速、超分、LoRA 模式、显存策略、写词/扩写模式等）：大小写、首尾空白自动规整，空串按默认值处理；不认识的值返回 422 并给出中文提示（「audio_mode 取值无效：'loud'，可选值为 …」）。以前这类值要么原样传给 tela 报错，要么悄悄回退成默认画幅。批量任务的 `kind` 仍接受中文别名，未收紧
- OpenAPI 里这些字段带上 enum，前端生成的类型变成联合字面量，写错值编译期就能发现
- 高频接口补上响应模型（`tmh3_studio/responses.py`）：`/api/status`、`/api/task`、`/api/batch/status`、`/api/batch/list`、`/api/library`、`/api/gallery`、`/api/workflows`、`/api/performance`、`/api/engine/version`。返回内容不变（未声明字段原样透传、不补默认值，测试逐字段比对 handler 原始输出），OpenAPI 里有了完整响应结构
- 前端响应类型（GenResult / TaskState / StatusResponse / Batch* / Library* / Workflows* / EngineCapabilities 等）改为从 OpenAPI 自动生成，不再手写；作品库分组与队列类型标签补上空值兜底
- Viggle 权重不再混进视频页 / Ref2VA 的主模型列表（`available_dit`），避免被自动选中后缺 `--preset viggle-remake` 而出错
- `SlotUpload` 抽成公共组件（视频页与换人页共用），支持视频预览与上传失败提示
- 推荐 tela 版本改为 **0.5.20**：在 0.5.18 基础上修复中文（非 UTF-8 代码页）Windows 的 Win32 1113 报错（tela #262），RelayVSR 支持 4×（#291）；能力表新增 `upscaler` / `upscaler_x4` / `win_acp_1113`
- （此前）推荐 tela 版本设为 **0.5.18**（`engine/version.py` 的 `RECOMMENDED_TELA`）：修复 0.5.9 起 32GB 内存电脑每次出片多等 20–30 秒加载文本编码器（tela #190），以及 0.5.16/0.5.17 INT4 主模型 `:branch` LoRA 崩溃（#187）。`/api/engine/version` 新增 `recommended` / `upgrade_recommended` / `anyflow2` / `text_spill_regression` / `branch_lora_crash`；`/api/check-update` 的 tela 项新增 `recommended` / `below_recommended`；`/api/local-versions` 新增 `tela_recommended`

### Fixed
- `.gitignore` 的 `lib/`、`assets/` 等规则误伤子目录，`frontend/src/lib/` 一直没传上 GitHub（克隆后前端无法构建）；现只匹配仓库根
- 同一秒内创建的两个批次会拿到相同批次号，后一个把前一个的历史记录和磁盘 json 覆盖掉（例如本地生成紧接着 MCP 提交）；现在同秒内自动加 `-2`、`-3` 后缀
- `--spark` 在 tela 0.5.x 上被误关（旧代码以为 0.5.0 移除了该参数，源码核实 0.4.37–0.5.8 都在）
- CHANGELOG 的 `[Unreleased]` 段曾被误插进维护约定引用块，已复位
- `mcp/bridge.py` 用到 `Any` 却没导入（F821）；清理 `updates/service.py`、`mcp/bridge.py` 未用导入与 `llm/router.py` 无占位 f-string（ruff F 全绿）
- 视频页 AnyFlow 提示里的推荐版本兜底值仍是 0.5.18，改为 0.5.20

### Removed
- 模型目录移除 24G+ 的「官方 Ref2VA 剪枝满血主模型 INT8（魔搭直连）」与「Viggle Remake 换人模型 INT8」；已放在本地的 INT8 模型仍可识别、手动选择

## [1.2.0] - 2026-12-07

### Added

- 图片生成页新增「图像编辑」子模式（与「文生图」并列切换）：步骤 1 上传区原图与参考图并列一排、中间竖虚线分隔（原图必填 1 张固定「图片1」，参考图最多 8 张「图片2..9」，说明文字分两排显示并着色），复用参考生视频同款素材卡片（点击缩略图插入标签、右上角 × 移除）；步骤 2 富文本提示词区，图片标签显示为带缩略图的中文彩色标签原子，无模板按钮，底部新增拖拽手柄可上下调整框高（默认高度已缩短），**输入 `@` 唤起已上传素材列表**（带缩略图与「图片N」编号，支持按名称/编号过滤、↑↓ 选择、Enter/Tab 确认、Esc 或点击外部关闭，选中后插入对应标签）；步骤 3 画面比例默认「跟随原图」（自动按原图宽高比匹配最接近档位，文字居中、无箭头图标），也可手动选。标签仅显示为中文，`data-tok` 仍保留 `<Picture N>` 原文，提交给引擎的提示词不变。生成复用现有 `/api/generate/image` 多参考图链路，原图作为第一张参考图提交；编辑模式的状态（子模式、素材、提示词、比例）纳入本地 UI 缓存

### Changed

- 图像编辑 `@` 素材列表改为跟随 `@` 字符悬浮显示（自动避让编辑器右边界，下方空间不足时上翻），列表项精简为「缩略图 + 图片N」标签，不再显示源文件名；列表弹出时默认不高亮任何项，↑↓ 才开始选择（回车/Tab 默认确认第一项）

### Fixed

- 修复图像编辑提示词框输入 `@` 后不显示素材列表：`renderEditMention()` 只渲染内容却没移除弹层的 `hidden` 类，导致列表被 CSS 隐藏；现在唤起时正常显示、关闭时重新隐藏
- 兼容 tela v0.5.0+ 引擎：上游在 ABI v4 重构中移除了 `--spark` 参数，本机引擎版本 ≥0.5.0 时自动跳过全部 `--spark on/off`（速度/画质策略、长视频分窗、ref2va 分窗共 4 处），旧版（0.4.x）行为完全不变；版本探测为空时按旧版处理，避免误伤默认安装

---

## [1.1.2] - 2026-12-07

### Fixed

- 「当前版本」与「检查更新」解耦：检查更新不再覆盖当前版本号显示，当前版本始终由 `/api/local-versions` 本地接口提供，点检查更新只负责显示「发现新版本」提示与更新按钮
- 启动不再自动弹出「实时日志监控面板」：任务轮询只允许本次会话由用户主动发起任务时展开日志，上次遗留的 running / last_error 状态不再触发面板；用户仍可点侧栏「实时日志」手动打开
- 版本更新页进入时即时显示本机版本号：新增 `/api/local-versions` 只读本地接口（不访问外网），「客户端版本」「Tela 主程序版本」当前版本由「未检查」改为直接显示实际版本号；点「检查更新」后覆盖为比对结果
- 一键更新无感化：修复点击「⚡ 一键更新」弹出右上角 toast 卡片的问题，失败/进度提示全部收进「版本更新」页内进度区，并加入真实进度条

---

## [1.1.1] - 2026-12-07

### Added

- README.md / README.en.md：标题下方 shields.io 语言 / 版本 / 引擎徽章行（English | 简体中文、Release v1.1.1、Best Engine tela v0.4.37），HTML 单行横排，三个徽章均可点击跳转（语言切中英文、Release 到 v1.1.1 tag、引擎到 tela 官方仓库）；修复 Markdown 嵌套写法在 GitHub / Hugging Face 渲染成竖排或源码的问题
- RELEASE_NOTES_v1.1.1.md：独立发布说明文件，随 GitHub Release 一同发布

### Changed

- README.md / README.en.md：引擎徽章由 tela v0.4.7 更新为 v0.4.37，与实际升级后的引擎版本一致
- Tela 引擎：从 v0.4.7（abi v2）升级到官方最新 v0.4.37（abi v3），整套替换 tela.exe / tela.dll / h3.dll / cublasLt64_12.dll / cudart64_12.dll；新增 v0.4.23 OpenAI HTTP API、v0.4.24 canvas 局部重绘 / FaceFix / RefMod / --shots、v0.4.35 --gpu-limit 显存节流、v0.4.36 Ref2VA 多参考视频等能力，旧调用参数保持兼容
- assets/ 与 presets/：同步 v0.4.37 版本（新增 qwen3vl-act-scales.safetensors、qwen2-tokenizer 更新、viggle-remake.txt preset），0.4.37 依赖外部 act scales，缺失会导致生成时报 act_scales=missing
- bin/tela.version：更新为 0.4.37，中台版本探测与「版本更新」页据此显示
- 发布包：zip 约 1.29GB → 约 1.4GB，新增 resources/assets/ 与 resources/presets/ 映射，解压根目录结构不变（tela studio.exe + outputs/）

### Fixed

- README.md / README.en.md：徽章回退到 HTML 单行横排写法（撤销本地 SVG + 表格方案），GitHub / Hugging Face 线上显示正常；WorkBuddy 预览面板与实际线上渲染存在差异，属预览器自身限制，不再为迁就预览器改动 README

### Removed

- screenshots/badges/：移除为兼容预览器临时下载的三个本地徽章 SVG（badge-language / badge-release / badge-engine）

---

## [1.1.0] - 2026-12-06

> v1.0 基线为 2026-12-05 19:05。本段收录此后全部改动，涵盖两个开发对话的合并结果。

### Added

- **MCP 服务一键启动与常驻**：桥接脚本收进仓库 `studio/tela_mcp_bridge.py`，`bootstrap.ps1` 随中台自动拉起；注册 Windows 计划任务 `TelaMCPBridge17861`（登录自启、失败自动重启 3 次）；桥接改用 `pythonw.exe` 消除启动黑框；MCP 工具由 20 个增至 24 个
- **设置中心「MCP 配置」栏**：位于 AI 识别与版本更新之间，含桥接服务状态与控制（刷新/启停/日志）、开机自动启动开关（HKCU Run 项 + 带端口检测的 `mcp-autostart.ps1`，避免与计划任务重复启动）、外部客户端接入地址一键复制、固定调用规范说明
- **批量任务队列**：`TaskManager` 新增 pending 队列、批次状态与落盘（`outputs/batches/*.json`），单 GPU 串行执行；新增 `/api/batch/submit|status|list|cancel|retry` 五个 API；桥接新增 4 个 batch 工具
- **当前队列与历史任务同页**：左侧 1/3 当前队列、右侧 2/3 历史任务；历史支持搜索、状态筛选、分页与滚动加载，可查看参数、查看成片、重试；重启后从磁盘恢复历史记录；队列卡片撑满页面底部
- **任务来源徽章**：队列与历史任务显示 MCP / 本地 / 未知三色标签，由 `X-Tela-Source` 请求头识别，重试归属于触发方
- **实时生成进度**：解析引擎 HUD 信号为 0–99% 数值，队列进度条平滑推进并标注当前阶段
- **MCP 规划规则注入工具返回值**：`PLANNING_RULES` 注入 `tela_workflows` 与 `tela_status` 的返回内容，约束外部 Agent 不要拆段拼接、不要弹方案确认、不要翻旧产物
- **方案意图自动映射**：按「成片/交付/高清」与「验证/草稿/预览」等意图词分别选用 `pika_8step_hd` 与 `pika_2step`
- **H3 提示词服务端规范化**：新增 `studio/h3_prompt_format.py`，自动生成六段正文、时间戳、`<d>[Chinese]` 台词与静默约束，并加入提交前 4 道校验；作品详情展示规范化后的真实提示词
- **设置中心「版本更新」栏目**：位于 AI 识别与开发与建议之间，分「客户端版本」（hb88888888/Tela-MinimaxH3-Studio）与「Tela 主程序版本」（sfumato-ai/tela）两卡展示当前版本；纯手动检查，进入页面不自动请求；`/api/check-update` 扩展为双仓库检查并兼容旧字段
- **品牌视觉落地（金橙光纤织物定稿）**：新增全套品牌图标与横幅，1:1 方图 + 深/浅横幅各 4 配色；窗口与桌面快捷方式改用金橙光纤 .ico；软件左上角品牌区接入金橙图标 + Georgia 衬线字标，随明暗主题自动切换深/浅两版
- **Electron 启动即时显示**：双击后窗口立即加载本地 boot 页（`desktop/boot.html`，与主界面 loading 视觉一致），后端在后台启动；就绪后自动切到真实前端，由前端全局 bootLoading 无感衔接，消除启动空档黑屏
- **免安装 zip 版与一键更新**：新增独立 electron-builder 打包工程，产出 `tela-studio-1.1.0-x64.zip`（exe 与作品库 `outputs/` 同在解压根目录）；设置里点「⚡ 一键更新」自动下载 / 解压 / 替换 / 重启，作品与配置原样保留、失败自动回滚

### Changed

- **默认 checkpoint 切换为 convrot**：ref2va auto 与两个 pika 工作流预设统一改用 `minimax_h3_ref2va_pruned_int8_convrot.safetensors`
- **15 秒长视频默认关闭分窗**：新增 `long_video_window` 配置，默认 `off`，需要旧行为可设 `on`
- **MCP 指令体系扩充**：instructions 由 5 条扩充至 3000+ 字符规范，并在工具描述与参数描述中重复关键约束
- **重试语义**：重试改为复制参数生成新任务，原任务状态与产物不变；支持对历史任务重试
- **队列任务 ID**：改为实例级唯一序列 `Q<时分秒微秒>_<6位序号>`，避免同秒碰撞
- **界面文案通用化**：去掉 LibTV 特指，改为「MCP 客户端 / 外部软件 / Agent」等通用表述
- **顶栏显卡名精简**：`shortGpuName()` 去冗长前缀、状态文字改「环境就绪」，显存括号由调用方拼回，最终显示 `RTX 4060 Ti (16G)`
- **启动器品牌化**：`desktop/setup-exe.js` 从 electron.exe 复制并用 rcedit 换品牌图标与版本资源（FileDescription / ProductName = `tela studio`），任务管理器显示名正确；`.gitignore` 豁免品牌资源确保发版不丢失
- **README 中英双版修订**：按免安装 zip 的实际路径与使用方式改写安装章节（zip 解压即用为主推、源码 bat 为备选）；核心功能表改用 HTML 表格并加 `white-space:nowrap` 修复模块名折行，补全图片 / 视频 / 换人 / MCP / AI 五个模块功能；封面横幅置顶全宽并新增任务队列 / 主题 / MCP / 性能截图

### Fixed

- **画面烧字幕**：Singularity_v2 checkpoint 会把 `<d>` 中文台词烧成画面字幕，切换 convrot 后消失（单变量验证）
- **15 秒视频内容循环**：分窗 `--window-rope local` 导致每窗重复演绎全段，默认关闭分窗后消除
- **音轨胡言乱语**：中文正文改为硬拦截，补齐英文 `<d>`、空场、无静默约束三道校验，音轨恢复为准确台词
- **时间戳被误删**：参数噪声清理曾误伤 `00:00`，改为占位保护并兼容 `At MM:SS.mmm` 格式
- **停止单任务误伤**：重试 ID 秒级碰撞导致按 ID 匹配时批量命中，改用唯一 ID 序列
- **外部智能体生成不进队列**：单任务接口现登记进 batch_state，完成后回填状态并归档
- **生图误套视频六段模板**：按任务 kind 分流 image / video，生图使用自然语言提示词
- **WorkBuddy MCP 生图来源误判为本地**：stdio MCP 补 `X-Tela-Source: mcp` 请求头与 UA 兜底识别
- **素材缺失仍占用显存**：提交层、执行层、重试层三层拦截并给出具体缺失路径
- **性能条与 MCP 悬浮窗**：修复显存/内存单位缺失、进度条内联 width 覆盖导致不显示、悬浮窗间隙导致无法操作
- **MCP 状态误报 stopped**：netstat 偶发失效时改用 socket 端口探测兜底
- **MCP 端口中断提示**：状态翻转时右下角弹出单行提示，首次加载在线不打扰
- **F5 刷新黑屏**：输入事件回调中同步 `loadURL` 会替换渲染进程，改为延迟执行 `reloadIgnoringCache`
- **渲染进程被 killed 后黑屏卡死**：崩溃时销毁并重建整个 BrowserWindow，重建后直接加载真实前端
- **作品详情关闭按钮**：文字按钮改为圆形叉号，并排除 Electron 拖动区域避免点击被吞
- **MCP 桥接四处参数问题**：单素材 `ref_image` 类型、multiref 的 `ref_items` 兼容、`LoraSpec` 字典判断、顶层 `seconds` 被方案默认值覆盖
- **队列刷新按钮**：补齐文字与点击动效，修复点击无效
- **生图脚本绕开中台**：`gen_art_batch.sh` 改走中台 API（新增 `gen_art_via_api.py`），生成任务可进队列与日志
- **中台黑屏卡死（GBK 解码）**：5 处 ffmpeg/ffprobe 的 `subprocess.run(capture_output=True)` 未指定编码，Windows 默认 GBK 解码子进程 UTF-8 输出抛异常拖垮线程池，统一加 `encoding="utf-8", errors="replace"`
- **白色主题下品牌图不显示**：品牌图改为深/浅双图叠放、由 CSS 按 `body.theme-dark` 切换，去掉 JS 动态改 src 的加载空窗
- **Tela 主程序版本探测**：改为优先读取 `bin/tela.version`（随主程序分发），升级时同步更新该文件；`.gitignore` 的 `bin/*` 豁免该文件确保随仓库分发
- **版本更新页细节**：占位文字改「未检查」避免误以为自动检查；移除仓库地址与「→ 最新版本 vX」显示；改为纯手动触发（移除 VER_CHECKED 缓存守卫）；`desktop/package.json` 将 electron/rcedit 归入 dependencies 确保新装环境能生成品牌 exe

### Removed

- 批量拼接（concat）功能及相关 API 字段：每个任务只生成自身内容
- 顶部窗口刷新按钮：因遮挡状态栏移除，保留 F5 / Ctrl+R 快捷键

---

[Unreleased]: https://github.com/hb88888888/Tela-MinimaxH3-Studio/compare/v1.1.2...HEAD
[1.1.2]: https://github.com/hb88888888/Tela-MinimaxH3-Studio/compare/v1.1.1...v1.1.2
[1.1.1]: https://github.com/hb88888888/Tela-MinimaxH3-Studio/compare/v1.1.0...v1.1.1
[1.1.0]: https://github.com/hb88888888/Tela-MinimaxH3-Studio/compare/v1.0...v1.1.0
