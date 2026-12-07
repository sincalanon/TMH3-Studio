import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 开发期把 API / 作品静态文件代理到 FastAPI（默认 17860），前端与后端可独立启动
const BACKEND = process.env.TELA_BACKEND_URL ?? "http://127.0.0.1:17860";

export default defineConfig({
  plugins: [react()],
  resolve: { alias: { "@": new URL("./src", import.meta.url).pathname } },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": { target: BACKEND, changeOrigin: false },
      "/outputs": { target: BACKEND, changeOrigin: false },
      "/legacy": { target: BACKEND, changeOrigin: false },
      "/static": { target: BACKEND, changeOrigin: false },
    },
  },
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false, target: "es2020" },
});
