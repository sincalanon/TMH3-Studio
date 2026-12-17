// TMH3 Studio 桌面壳（Tauri 2，Phase 5）。
//
// 只做「壳」：拉起并守护本地 Python 后端（python -m tmh3_studio），健康检查通过后让窗口加载
// http://127.0.0.1:17860；推理仍全部由后端调用 tela 完成。
// - 单实例：第二次双击只会把已有窗口拉到前台。
// - 托盘：显示主窗口 / 退出。
// - 守护：后端意外退出时自动重启（10 分钟内最多 3 次），退出应用时连同 tela 子进程一起结束。
// - 免安装目录结构（tools/package_portable.py 生成）：
//     TMH3-Studio.exe  python_embeded\python.exe  backend\tmh3_studio\  frontend\dist\  bin\tela.exe  assets\  presets\
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, RunEvent, WebviewWindow};

const DEFAULT_PORT: u16 = 17860;
const BOOT_TIMEOUT: Duration = Duration::from_secs(180);
const MAX_RESTARTS: usize = 3;
const RESTART_WINDOW: Duration = Duration::from_secs(600);
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

#[derive(Clone)]
struct Backend {
    child: Arc<Mutex<Option<Child>>>,
    quitting: Arc<AtomicBool>,
    root: PathBuf,
    port: u16,
}

fn app_root() -> PathBuf {
    if let Ok(r) = std::env::var("TMH3_STUDIO_ROOT") {
        if !r.trim().is_empty() {
            return PathBuf::from(r.trim());
        }
    }
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(Path::to_path_buf))
        .unwrap_or_else(|| PathBuf::from("."));
    // 开发时 exe 在 desktop-tauri/src-tauri/target/<profile>/ 下：向上找含 backend/ 的目录
    let mut cur = Some(exe_dir.as_path());
    while let Some(dir) = cur {
        if dir.join("backend").join("tmh3_studio").is_dir() {
            return dir.to_path_buf();
        }
        cur = dir.parent();
    }
    exe_dir
}

fn port() -> u16 {
    std::env::var("TMH3_STUDIO_PORT")
        .ok()
        .and_then(|v| v.trim().parse().ok())
        .unwrap_or(DEFAULT_PORT)
}

fn python_exe(root: &Path) -> PathBuf {
    if let Ok(p) = std::env::var("TMH3_PYTHON") {
        if !p.trim().is_empty() {
            return PathBuf::from(p.trim());
        }
    }
    // 免安装包自带的嵌入式 Python 目录沿用旧版命名 python_embeded（bootstrap.ps1 也认这个名字）
    for dir in ["python_embeded", "python"] {
        let embedded = root.join(dir).join(if cfg!(windows) { "python.exe" } else { "bin/python3" });
        if embedded.is_file() {
            return embedded;
        }
    }
    PathBuf::from(if cfg!(windows) { "python" } else { "python3" })
}

/// GET /api/health（HTTP/1.0，免依赖）；200 即就绪
fn healthy(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(800)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_millis(1500)));
    if s
        .write_all(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        .is_err()
    {
        return false;
    }
    let mut buf = [0u8; 128];
    match s.read(&mut buf) {
        Ok(n) if n > 12 => {
            let head = String::from_utf8_lossy(&buf[..n]);
            head.starts_with("HTTP/1.") && head[8..].trim_start().starts_with("200")
        }
        _ => false,
    }
}

fn log_path(root: &Path) -> PathBuf {
    let dir = root.join(".tela-studio-userdata");
    let _ = fs::create_dir_all(&dir);
    dir.join("backend.log")
}

fn spawn_backend(b: &Backend) -> std::io::Result<Child> {
    let log = OpenOptions::new().create(true).append(true).open(log_path(&b.root))?;
    let mut log2 = log.try_clone()?;
    let _ = writeln!(log2, "\n===== 桌面壳启动后端（端口 {}）=====", b.port);
    let mut cmd = Command::new(python_exe(&b.root));
    cmd.args(["-X", "utf8", "-m", "tmh3_studio"])
        .current_dir(&b.root)
        .env("TMH3_STUDIO_ROOT", &b.root)
        .env("TMH3_STUDIO_PORT", b.port.to_string())
        .env("TMH3_FRONTEND_DIST", b.root.join("frontend").join("dist"))
        .env("PYTHONPATH", b.root.join("backend"))
        .env("PYTHONIOENCODING", "utf-8")
        .env("PYTHONUNBUFFERED", "1")
        .env("TELA_NO_BROWSER", "1")
        .stdin(Stdio::null())
        .stdout(Stdio::from(log))
        .stderr(Stdio::from(log2));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.spawn()
}

/// 结束后端及其子进程（tela 渲染中的子进程也一起结束）
fn kill_backend(b: &Backend) {
    if let Some(mut child) = b.child.lock().unwrap().take() {
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            let _ = Command::new("taskkill")
                .args(["/PID", &child.id().to_string(), "/T", "/F"])
                .creation_flags(CREATE_NO_WINDOW)
                .status();
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn boot_status(win: &WebviewWindow, msg: &str) {
    let js = format!("window.__bootStatus && window.__bootStatus({})", serde_json::to_string(msg).unwrap_or_default());
    let _ = win.eval(&js);
}

fn boot_fail(win: &WebviewWindow, msg: &str) {
    let js = format!("window.__bootFail && window.__bootFail({})", serde_json::to_string(msg).unwrap_or_default());
    let _ = win.eval(&js);
}

fn open_app(win: &WebviewWindow, port: u16) {
    let _ = win.eval(&format!("window.location.replace('http://127.0.0.1:{port}/?appmode=1')"));
}

/// 启动 + 等待就绪；已有后端在跑（比如用 bat 起过）就直接复用
fn start_and_wait(app: &AppHandle, b: &Backend) -> Result<(), String> {
    let win = app.get_webview_window("main");
    if healthy(b.port) {
        return Ok(());
    }
    match spawn_backend(b) {
        Ok(child) => *b.child.lock().unwrap() = Some(child),
        Err(e) => return Err(format!("无法启动 Python 后端：{e}（{}）", python_exe(&b.root).display())),
    }
    let t0 = Instant::now();
    while t0.elapsed() < BOOT_TIMEOUT {
        if healthy(b.port) {
            return Ok(());
        }
        if let Some(child) = b.child.lock().unwrap().as_mut() {
            if let Ok(Some(status)) = child.try_wait() {
                return Err(format!("后端启动失败（退出码 {status}），详见 {}", log_path(&b.root).display()));
            }
        }
        if let Some(w) = &win {
            boot_status(w, &format!("正在启动创作中台（{} 秒）", t0.elapsed().as_secs()));
        }
        thread::sleep(Duration::from_millis(500));
    }
    Err(format!("等待后端超过 {} 秒，详见 {}", BOOT_TIMEOUT.as_secs(), log_path(&b.root).display()))
}

/// 守护：后端意外退出就重启（10 分钟内最多 3 次）
fn watchdog(app: AppHandle, b: Backend) {
    let mut restarts: Vec<Instant> = Vec::new();
    loop {
        thread::sleep(Duration::from_secs(2));
        if b.quitting.load(Ordering::SeqCst) {
            return;
        }
        let exited = match b.child.lock().unwrap().as_mut() {
            Some(child) => matches!(child.try_wait(), Ok(Some(_))),
            None => false, // 复用外部后端时不守护
        };
        if !exited {
            continue;
        }
        restarts.retain(|t| t.elapsed() < RESTART_WINDOW);
        let win = app.get_webview_window("main");
        if restarts.len() >= MAX_RESTARTS {
            b.child.lock().unwrap().take();
            if let Some(w) = &win {
                let _ = w.eval("document.title = 'TMH3 Studio（后端已停止，请重启应用）'");
            }
            return;
        }
        restarts.push(Instant::now());
        b.child.lock().unwrap().take();
        match start_and_wait(&app, &b) {
            Ok(()) => {
                if let Some(w) = &win {
                    let _ = w.eval("window.location.reload()");
                }
            }
            Err(e) => {
                if let Some(w) = &win {
                    boot_fail(w, &e);
                }
            }
        }
    }
}

fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn main() {
    let backend = Backend {
        child: Arc::new(Mutex::new(None)),
        quitting: Arc::new(AtomicBool::new(false)),
        root: app_root(),
        port: port(),
    };
    let for_exit = backend.clone();

    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| show_main(app)))
        .setup(move |app| {
            let show = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "退出 TMH3 Studio", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show, &quit])?;
            let mut tray = TrayIconBuilder::with_id("main-tray")
                .tooltip("TMH3 Studio")
                .menu(&menu)
                .on_menu_event(|app, ev| match ev.id.as_ref() {
                    "show" => show_main(app),
                    "quit" => app.exit(0),
                    _ => {}
                });
            if let Some(icon) = app.default_window_icon() {
                tray = tray.icon(icon.clone());
            }
            tray.build(app)?;

            let handle = app.handle().clone();
            let b = backend.clone();
            thread::spawn(move || {
                let res = start_and_wait(&handle, &b);
                let win = handle.get_webview_window("main");
                match res {
                    Ok(()) => {
                        if let Some(w) = &win {
                            open_app(w, b.port);
                        }
                        watchdog(handle.clone(), b);
                    }
                    Err(e) => {
                        if let Some(w) = &win {
                            boot_fail(w, &e);
                        }
                    }
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("TMH3 Studio 启动失败")
        .run(move |_app, event| {
            if let RunEvent::Exit = event {
                for_exit.quitting.store(true, Ordering::SeqCst);
                kill_backend(&for_exit);
            }
        });
}
