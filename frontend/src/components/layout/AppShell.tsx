import { useEffect } from "react";
import { Outlet } from "react-router-dom";
import { getShell } from "@/lib/shell";
import { useUiStore } from "@/stores/ui";
import { Sidebar } from "./Sidebar";
import { TopBar } from "./TopBar";

export function AppShell() {
  const theme = useUiStore((s) => s.theme);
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
