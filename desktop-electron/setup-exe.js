/*
 * 启动前准备脚本：任务栏图标 + 任务管理器显示名。
 *
 * 背景：Windows 任务栏图标取自进程 exe 的资源图标，而不是 BrowserWindow.icon；
 * 任务管理器的「描述 / 名称」取自 exe 版本资源的 FileDescription / ProductName。
 * 启动器直接跑 electron.exe 会显示 Electron 默认图标与 "Electron" 字样。
 * 这里复制一份 electron.exe 为 TelaStudio.exe，用 rcedit 换成品牌图标与品牌名，
 * 使其在任务管理器中显示为 "tela studio"。
 *
 * 只在缺失、图标更新或版本名称不符时重建，避免每次启动都复制 250MB。
 * 依赖：node_modules/rcedit（package.json devDependencies）。
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const DIST = path.join(__dirname, 'node_modules', 'electron', 'dist');
const SRC_EXE = path.join(DIST, 'electron.exe');
const OUT_EXE = path.join(DIST, 'TelaStudio.exe');
const ICO = path.join(__dirname, 'app.ico');
const RCEDIT = path.join(__dirname, 'node_modules', 'rcedit', 'bin', 'rcedit.exe');
const DISPLAY_NAME = 'tela studio';

function getVersionString(key) {
  try {
    return execFileSync(RCEDIT, [OUT_EXE, '--get-version-string', key], { encoding: 'utf-8' }).trim();
  } catch (e) { return ''; }
}

function needsBuild() {
  if (!fs.existsSync(OUT_EXE)) return true;
  const icoMtime = fs.statSync(ICO).mtimeMs;
  const exeMtime = fs.statSync(OUT_EXE).mtimeMs;
  if (exeMtime < icoMtime) return true;                    // 图标更新过则重建
  if (getVersionString('FileDescription') !== DISPLAY_NAME) return true;  // 名称不符则重建
  return false;
}

try {
  if (!fs.existsSync(SRC_EXE)) {
    console.error('[setup-exe] 缺少 electron.exe，请先 npm install');
    process.exit(1);
  }
  if (needsBuild()) {
    console.log('[setup-exe] 正在生成品牌 exe（图标 + 任务管理器名称）...');
    fs.copyFileSync(SRC_EXE, OUT_EXE);
    execFileSync(RCEDIT, [OUT_EXE, '--set-icon', ICO], { stdio: 'inherit' });
    execFileSync(RCEDIT, [OUT_EXE, '--set-version-string', 'FileDescription', DISPLAY_NAME], { stdio: 'inherit' });
    execFileSync(RCEDIT, [OUT_EXE, '--set-version-string', 'ProductName', DISPLAY_NAME], { stdio: 'inherit' });
    execFileSync(RCEDIT, [OUT_EXE, '--set-version-string', 'InternalName', DISPLAY_NAME], { stdio: 'inherit' });
    execFileSync(RCEDIT, [OUT_EXE, '--set-version-string', 'OriginalFilename', 'TelaStudio.exe'], { stdio: 'inherit' });
    execFileSync(RCEDIT, [OUT_EXE, '--set-version-string', 'CompanyName', 'Tela Studio'], { stdio: 'inherit' });
    console.log('[setup-exe] 完成：任务管理器将显示 "' + DISPLAY_NAME + '"');
  } else {
    console.log('[setup-exe] exe 已是最新，跳过');
  }
} catch (e) {
  console.error('[setup-exe] 失败:', e.message);
  process.exit(1);
}
