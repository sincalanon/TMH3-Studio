import { useEffect } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { useStatus } from "@/hooks/queries";
import { getShell } from "@/lib/shell";
import { useUiStore } from "@/stores/ui";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell() {
  const theme = useUiStore((s) => s.theme);
  const { data: status } = useStatus();
  const loc = useLocation();
  const nav = useNavigate();
  useEffect(() => {
    // 首次使用（还没配置过模型目录）：自动进入首次配置向导
    if (status && status.config.onboarding_done === false && loc.pathname !== "/setup") nav("/setup", { replace: true });
  }, [status, loc.pathname, nav]);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    // 与旧版一致：同步窗口底色，避免切主题 / 重载时闪白
    getShell()?.setBackgroundColor?.(theme === "dark" ? "#0f1220" : "#f5f7fb");
  }, [theme]);
  return (
    <div className="app">
      <TopBar />
      <Sidebar />
      <main className="main">
        <Outlet />
      </main>
    </div>
  );
}
