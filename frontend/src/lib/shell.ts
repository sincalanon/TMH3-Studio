/**
 * 桌面壳抽象：前端只依赖这个接口，不直接依赖 Electron 或 Tauri。
 * - Electron：desktop-electron/preload.js 注入的 window.telaShell（沿用旧版）
 * - Tauri 2：Phase 5 接入 @tauri-apps/api/window 实现同一接口
 * - 普通浏览器：返回 null，界面隐藏窗口按钮
 */
export interface DesktopShell {
  kind: "electron" | "tauri";
  minimize(): void;
  toggleMaximize(): void;
  close(): void;
  setBackgroundColor?(color: string): void;
}

interface ElectronShell {
  isElectron: boolean;
  minimize(): void;
  maximize(): void;
  close(): void;
  setBackgroundColor(color: string): void;
}

declare global {
  interface Window {
    telaShell?: ElectronShell;
    __TAURI_INTERNALS__?: unknown;
  }
}

export function getShell(): DesktopShell | null {
  const e = window.telaShell;
  if (e?.isElectron) {
    return {
      kind: "electron",
      minimize: () => e.minimize(),
      toggleMaximize: () => e.maximize(),
      close: () => e.close(),
      setBackgroundColor: (c) => e.setBackgroundColor(c),
    };
  }
  // Tauri 2 使用原生标题栏（decorations: true），无需前端窗口按钮；Phase 5 如改无边框再补实现
  return null;
}
