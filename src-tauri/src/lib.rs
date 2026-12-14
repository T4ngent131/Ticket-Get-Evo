use serde::Serialize;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};
use tauri::{Manager, State};

#[cfg(target_os = "windows")]
use std::os::windows::process::CommandExt;

#[derive(Clone, Serialize)]
pub struct BackendInfo {
    pub url: String,
    pub token: String,
}

struct SidecarState {
    info: BackendInfo,
    child: Mutex<Option<Child>>,
}

impl Drop for SidecarState {
    fn drop(&mut self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(mut c) = guard.take() {
                let _ = c.kill();
            }
        }
    }
}

#[tauri::command]
fn get_backend_info(state: State<'_, SidecarState>) -> BackendInfo {
    state.info.clone()
}

#[tauri::command]
fn exit_app(app: tauri::AppHandle, state: State<'_, SidecarState>) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut c) = guard.take() {
            let _ = c.kill();
        }
    }
    app.exit(0);
}

fn generate_token() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("tg-{}-{}", std::process::id(), nanos)
}

fn spawn_python_sidecar(token: &str, mock: bool) -> Result<(BackendInfo, Child), String> {
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()));

    let prod_sidecar = exe_dir
        .as_ref()
        .map(|d| d.join("ticketbot-api.exe"))
        .filter(|p| p.is_file());

    let mut cmd = if let Some(sidecar_exe) = prod_sidecar {
        let mut c = Command::new(&sidecar_exe);
        if let Some(dir) = sidecar_exe.parent() {
            c.current_dir(dir);
        }
        c.args(["--host", "127.0.0.1", "--port", "0", "--token", token]);
        c
    } else {
        let cwd = std::env::current_dir().map_err(|e| e.to_string())?;
        let root = if cwd.ends_with("src-tauri") {
            cwd.parent().unwrap_or(&cwd).to_path_buf()
        } else {
            cwd
        };
        let venv_py: PathBuf = root.join(".venv").join("Scripts").join("python.exe");
        let python_cmd = if venv_py.is_file() {
            venv_py.to_string_lossy().to_string()
        } else {
            "python".to_string()
        };
        let mut c = Command::new(python_cmd);
        c.current_dir(&root);
        c.args(["-m", "core.api_server", "--host", "127.0.0.1", "--port", "0", "--token", token]);
        c
    };

    if mock {
        cmd.arg("--mock");
    }

    #[cfg(target_os = "windows")]
    {
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    let mut child = cmd
        .stdout(Stdio::piped())
        .stderr(Stdio::inherit())
        .spawn()
        .map_err(|e| format!("无法启动 Python Sidecar: {e}"))?;

    let stdout = child.stdout.take().ok_or("Sidecar stdout 不可用")?;
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    for _ in 0..30 {
        line.clear();
        let n = reader.read_line(&mut line).map_err(|e| e.to_string())?;
        if n == 0 {
            break;
        }
        if let Some(json_part) = line.strip_prefix("TICKETBOT_API_READY ") {
            let v: serde_json::Value = serde_json::from_str(json_part.trim()).map_err(|e| e.to_string())?;
            let url = v["url"].as_str().unwrap_or("http://127.0.0.1:18765").to_string();
            return Ok((
                BackendInfo {
                    url,
                    token: token.to_string(),
                },
                child,
            ));
        }
    }
    let _ = child.kill();
    Err("等待 Python Sidecar 就绪超时".to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let token = generate_token();
    let mock = std::env::args().any(|a| a == "--mock");
    let (info, child) = spawn_python_sidecar(&token, mock).unwrap_or_else(|err| {
        eprintln!("[Ticket-Get] {err}");
        std::process::exit(1);
    });

    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(SidecarState {
            info,
            child: Mutex::new(Some(child)),
        })
        .invoke_handler(tauri::generate_handler![get_backend_info, exit_app])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::Destroyed = event {
                let state = window.state::<SidecarState>();
                if let Ok(mut guard) = state.child.lock() {
                    if let Some(mut c) = guard.take() {
                        let _ = c.kill();
                    }
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
}
