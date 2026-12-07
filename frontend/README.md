# frontend

TypeScript + React 18 + Vite 5。服务端状态用 TanStack Query，客户端状态用 Zustand。

- `src/api/`：`client.ts` 统一请求（带 `X-Tela-Source: local`），`endpoints.ts` 按模块封装，`openapi.d.ts` 由后端生成
- `src/features/<模块>/`：每个页面一个目录
- `src/lib/shell.ts`：桌面壳抽象（Electron / Tauri / 浏览器）

新增接口的流程：后端加 Pydantic 模型 → `npm run gen:api` → 在 `endpoints.ts` 加函数 → 在 `hooks/queries.ts` 加 hook。
