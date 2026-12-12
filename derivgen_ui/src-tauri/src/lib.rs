use std::io::{Write, BufReader, BufRead};
use std::process::{Command, Stdio, Child, ChildStdout, ChildStdin};
use std::sync::Mutex;
use std::path::PathBuf;
use tauri::Emitter;

use std::sync::Arc;

struct EngineIo {
    stdin: ChildStdin,
    reader: BufReader<ChildStdout>,
}

struct EngineState {
    child: Mutex<Option<Child>>,
    io: Arc<Mutex<Option<EngineIo>>>,
}

fn exchange_engine_command<W: Write, R: BufRead, F: FnMut(&str)>(
    stdin: &mut W,
    reader: &mut R,
    cmd_json: &str,
    mut on_progress: F,
) -> Result<String, String> {
    writeln!(stdin, "{}", cmd_json).map_err(|e| format!("Write error: {}", e))?;
    stdin.flush().map_err(|e| format!("Flush error: {}", e))?;

    let mut line = String::new();
    loop {
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => return Err("Engine process died".to_string()),
            Err(e) => return Err(format!("Read error: {}", e)),
            Ok(_) => {
                let trimmed = line.trim();
                if trimmed.is_empty() { continue; }
                if trimmed.contains("\"type\": \"progress\"") {
                    on_progress(trimmed);
                    continue;
                }
                if (trimmed.contains("\"status\": \"success\"") || trimmed.contains("\"status\": \"error\""))
                    && !trimmed.contains("\"status\": \"ready\"") {
                    return Ok(line.to_string());
                }
            }
        }
    }
}

#[tauri::command]
fn start_engine(state: tauri::State<EngineState>) -> Result<String, String> {
    let mut child_guard = state.child.lock().unwrap();

    // Robustness: if the previous engine process died (crash / killed / update),
    // clear stale handles so we can respawn instead of returning
    // "already running" forever with a dead pipe.
    if let Some(child) = child_guard.as_mut() {
        match child.try_wait() {
            Ok(None) => return Ok("Engine already running".to_string()),
            _ => {
                *child_guard = None;
                *state.io.lock().unwrap() = None;
            }
        }
    }

    // Attempt to locate the sidecar executable
    let mut engine_path: Option<PathBuf> = None;

    if let Ok(exe_dir) = std::env::current_exe() {
        if let Some(parent) = exe_dir.parent() {
            let paths_to_try = vec![
                parent.join("derivgen-engine-x86_64-pc-windows-msvc.exe"),
                parent.join("binaries/derivgen-engine-x86_64-pc-windows-msvc.exe"),
                parent.join("../../binaries/derivgen-engine-x86_64-pc-windows-msvc.exe"),
                parent.join("../../../src-tauri/binaries/derivgen-engine-x86_64-pc-windows-msvc.exe"),
            ];

            for path in paths_to_try {
                if path.exists() {
                    engine_path = Some(path);
                    break;
                }
            }
        }
    }

    let mut command = if let Some(ref exe) = engine_path {
        Command::new(exe)
    } else {
        // DEV FALLBACK: no packaged sidecar found -> run the Python engine directly.
        // Locate derivgen_tools/main.py relative to the running executable
        // (target/debug or target/release) or via DERIVGEN_ENGINE_DIR env var.
        let mut tools_dir: Option<PathBuf> = None;
        if let Ok(dir) = std::env::var("DERIVGEN_ENGINE_DIR") {
            let p = PathBuf::from(dir);
            if p.join("main.py").exists() { tools_dir = Some(p); }
        }
        if tools_dir.is_none() {
            if let Ok(exe_dir) = std::env::current_exe() {
                let mut cur = exe_dir.parent().map(|p| p.to_path_buf());
                for _ in 0..6 {
                    match cur {
                        Some(ref dir) => {
                            let cand = dir.join("derivgen_tools");
                            if cand.join("main.py").exists() { tools_dir = Some(cand); break; }
                            cur = dir.parent().map(|p| p.to_path_buf());
                        }
                        None => break,
                    }
                }
            }
        }
        let tools_dir = tools_dir.ok_or(
            "Sidecar exe not found and derivgen_tools/main.py not located. \
             Set DERIVGEN_ENGINE_DIR to the derivgen_tools directory.".to_string())?;

        let python = std::env::var("DERIVGEN_PYTHON")
            .unwrap_or_else(|_| r"D:\conda\envs\derivgen_win\python.exe".to_string());
        let mut c = Command::new(&python);
        c.arg("-u").arg(tools_dir.join("main.py")).current_dir(&tools_dir);
        // ★ 引擎 stdio 协议为 UTF-8（Rust read_line 按 UTF-8 解码）。中文 Windows
        //   默认 cp936，子进程 print 中文日志会输出 GBK → "stream did not contain
        //   valid UTF-8" 读循环中断、界面卡死（2026-11-28 用户双击 bat 实测）。
        //   强制 Python UTF-8 模式，与启动方式/系统代码页无关。
        c.env("PYTHONUTF8", "1").env("PYTHONIOENCODING", "utf-8");
        c
    };
    command.stdin(Stdio::piped())
           .stdout(Stdio::piped())
           .stderr(Stdio::null()); // CRITICAL: Must be null to prevent pipe buffer deadlock since we don't read stderr

    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // Hide console window
    }

    let mut child = command.spawn()
        .map_err(|e| format!("Failed to spawn engine: {}", e))?;

    // Take ownership of stdin/stdout to prevent shared state issues
    let stdin = child.stdin.take().ok_or("Failed to capture stdin")?;
    let stdout = child.stdout.take().ok_or("Failed to capture stdout")?;
    let mut reader = BufReader::new(stdout);
    
    // SYNC: Consume the initial "ready" message from Python
    let mut init_line = String::new();
    while reader.read_line(&mut init_line).is_ok() {
        if init_line.contains("\"status\": \"ready\"") {
            break;
        }
        init_line.clear();
    }

    *state.io.lock().unwrap() = Some(EngineIo { stdin, reader });
    *child_guard = Some(child);
    
    Ok("Engine started".to_string())
}

#[tauri::command]
async fn send_command_to_engine(window: tauri::Window, state: tauri::State<'_, EngineState>, cmd_json: String) -> Result<String, String> {
    let io = Arc::clone(&state.io);
    match tokio::task::spawn_blocking(move || {
        let mut io_guard = io.lock().unwrap();
        let engine = io_guard.as_mut().ok_or("Engine I/O not initialized")?;
        exchange_engine_command(&mut engine.stdin, &mut engine.reader, &cmd_json, |line| {
            let _ = window.emit("engine-progress", line);
        })
    }).await {
        Ok(result) => result,
        Err(_) => Err("Background thread panicked".to_string()),
    }
}

// ★ 单实例护栏（2026-11-28）：两个实例共用同一 WebView2 用户目录会互相
//   破坏渲染面 → 白屏/崩溃（用户实测）。命名 Mutex 零依赖实现单实例：
//   已有实例时静默退出，避免与用户正在操作的实例抢 profile。
#[cfg(windows)]
fn acquire_single_instance() -> Option<isize> {
    extern "system" {
        fn CreateMutexW(attrs: *const std::ffi::c_void, initial: i32, name: *const u16) -> isize;
        fn GetLastError() -> u32;
    }
    let name: Vec<u16> = "DerivGenWorkstationSingleInstance"
        .encode_utf16().chain(std::iter::once(0)).collect();
    unsafe {
        let h = CreateMutexW(std::ptr::null(), 0, name.as_ptr());
        if h == 0 { return None; }
        if GetLastError() == 183 { // ERROR_ALREADY_EXISTS
            return None;
        }
        Some(h) // 句柄 intentionally 不关闭，进程存活期间持有
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(windows)]
    let _instance_guard = match acquire_single_instance() {
        Some(h) => h,
        None => return, // 已有实例在运行，静默退出
    };
    tauri::Builder::default()
        .manage(EngineState {
            child: Mutex::new(None),
            io: Arc::new(Mutex::new(None)),
        })
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![start_engine, send_command_to_engine])
        .setup(|app| {
            // WORKAROUND: WebView2 occasionally fails the initial navigation to the
            // Vite dev server (window stays blank). If the page has not left
            // about:blank after a grace period, force navigation explicitly.
            use tauri::Manager;
            if let Some(w) = app.get_webview_window("main") {
                std::thread::spawn(move || {
                    // Poll for up to ~12s; force navigation if the initial load
                    // never left about:blank (WebView2 startup race).
                    for _ in 0..6 {
                        std::thread::sleep(std::time::Duration::from_secs(2));
                        let stuck = match w.url() {
                            Ok(u) => u.as_str() == "about:blank",
                            Err(_) => true,
                        };
                        if stuck {
                            if let Ok(url) = "http://localhost:1420/".parse() {
                                let _ = w.navigate(url);
                            }
                        } else {
                            break;
                        }
                    }
                });
            }
            Ok(())
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}

#[cfg(test)]
mod tests {
    use super::exchange_engine_command;
    use std::io::{BufReader, Cursor};

    #[test]
    fn exchange_preserves_command_response_pairing_and_progress() {
        let incoming = concat!(
            "{\"type\": \"progress\", \"current\": 1, \"total\": 2}\n",
            "{\"status\": \"success\", \"command\": \"get_csv_columns\", \"columns\": [\"mz\"]}\n"
        );
        let mut reader = BufReader::new(Cursor::new(incoming.as_bytes()));
        let mut stdin = Vec::new();
        let mut progress = Vec::new();
        let response = exchange_engine_command(
            &mut stdin,
            &mut reader,
            "{\"command\":\"get_csv_columns\"}",
            |line| progress.push(line.to_string()),
        ).unwrap();

        assert_eq!(String::from_utf8(stdin).unwrap(), "{\"command\":\"get_csv_columns\"}\n");
        assert_eq!(progress, vec!["{\"type\": \"progress\", \"current\": 1, \"total\": 2}"]);
        assert!(response.contains("\"command\": \"get_csv_columns\""));
        assert!(response.contains("\"columns\": [\"mz\"]"));
    }
}
