//! Python backend sidecar (`python-backend/`): start, wait for `/health`, restart with backoff
//! after a crash, stop on exit and before an update. See docs/architecture/system-design.md 4.3.

use serde::Serialize;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, State};
use tokio::process::{Child, Command};
use tokio::sync::{watch, Mutex};

const BINARY_NAME: &str = "meetily-own-backend";
const HEALTH_TIMEOUT: Duration = Duration::from_secs(30);
const STOP_TIMEOUT: Duration = Duration::from_secs(3);
/// A process that ran this long counts as healthy: the next crash restarts it after 1 s again.
const STABLE_RUN: Duration = Duration::from_secs(60);
const MAX_BACKOFF: Duration = Duration::from_secs(30);

#[derive(Clone, Debug, PartialEq, Serialize)]
pub struct BackendUrl {
    pub url: String,
    pub token: String,
}

pub struct BackendSidecar {
    binary: PathBuf,
    data_dir: Option<PathBuf>,
    ready: watch::Sender<Option<BackendUrl>>,
    child: Mutex<Option<Child>>,
    stopped: AtomicBool,
}

pub type BackendSidecarState = Arc<BackendSidecar>;

/// Starts the sidecar in the background, or uses `MEETILY_BACKEND_URL` (dev mode) and starts nothing.
pub fn start(app: &AppHandle) {
    let binary = std::env::current_exe()
        .ok()
        .and_then(|exe| exe.parent().map(|dir| dir.join(BINARY_NAME)))
        .unwrap_or_else(|| PathBuf::from(BINARY_NAME));
    let sidecar = BackendSidecar::new(binary, app.path().app_data_dir().ok());
    app.manage(sidecar.clone());

    if let Ok(url) = std::env::var("MEETILY_BACKEND_URL") {
        log::info!("MEETILY_BACKEND_URL is set: the app does not start the backend sidecar");
        let token = std::env::var("MEETILY_BACKEND_TOKEN").unwrap_or_default();
        sidecar.ready.send_replace(Some(BackendUrl { url, token }));
        return;
    }
    tauri::async_runtime::spawn(sidecar.supervise());
}

impl BackendSidecar {
    pub fn new(binary: PathBuf, data_dir: Option<PathBuf>) -> Arc<Self> {
        Arc::new(Self {
            binary,
            data_dir,
            ready: watch::channel(None).0,
            child: Mutex::new(None),
            stopped: AtomicBool::new(false),
        })
    }

    /// Runs the sidecar until `stop()`; restarts it with backoff when it exits or does not get healthy.
    pub async fn supervise(self: Arc<Self>) {
        let mut backoff = Duration::from_secs(1);
        while !self.stopped.load(Ordering::SeqCst) {
            let started = Instant::now();
            if let Err(e) = self.run_once().await {
                log::error!("Backend sidecar: {}", e);
            }
            self.ready.send_replace(None);
            if self.stopped.load(Ordering::SeqCst) {
                break;
            }
            if started.elapsed() >= STABLE_RUN {
                backoff = Duration::from_secs(1);
            }
            log::warn!("Backend sidecar stopped; restart in {:?}", backoff);
            tokio::time::sleep(backoff).await;
            backoff = (backoff * 2).min(MAX_BACKOFF);
        }
    }

    /// Starts 1 process and returns when it exits.
    async fn run_once(&self) -> Result<(), String> {
        let port = free_port()?;
        let token = make_token();
        let ffmpeg = tokio::task::spawn_blocking(crate::audio::ffmpeg::find_ffmpeg_path)
            .await
            .ok()
            .flatten();

        let mut command = Command::new(&self.binary);
        command
            .arg("--port")
            .arg(port.to_string())
            .arg("--parent-pid")
            .arg(std::process::id().to_string())
            // Not --token: every user on the Mac can read process arguments with `ps`.
            .env("MEETILY_BACKEND_TOKEN", &token)
            .kill_on_drop(true);
        // Own process group: a PyInstaller onefile binary is a bootloader with Python as its child, and kill() must reach both.
        command.process_group(0);
        if let Some(dir) = &self.data_dir {
            command.arg("--data-dir").arg(dir);
        }
        if let Some(path) = &ffmpeg {
            command.arg("--ffmpeg-path").arg(path);
        }

        let child = command
            .spawn()
            .map_err(|e| format!("cannot start {}: {}", self.binary.display(), e))?;
        log::info!("Backend sidecar started (pid {:?}, port {})", child.id(), port);
        {
            let mut slot = self.child.lock().await;
            if self.stopped.load(Ordering::SeqCst) {
                return Ok(()); // stop() came first; kill_on_drop ends the process.
            }
            *slot = Some(child);
        }

        let url = format!("http://127.0.0.1:{}", port);
        let client = reqwest::Client::new();
        let deadline = Instant::now() + HEALTH_TIMEOUT;
        let mut healthy = false;
        loop {
            if let Some(status) = self.exit_status().await {
                if status.success() {
                    log::info!("Backend sidecar exited cleanly");
                    return Ok(());
                }
                return Err(format!("exited with {}", status));
            }
            if !healthy {
                let ok = client
                    .get(format!("{}/health", url))
                    .bearer_auth(&token)
                    .timeout(Duration::from_secs(1))
                    .send()
                    .await
                    .map(|r| r.status().is_success())
                    .unwrap_or(false);
                if ok {
                    healthy = true;
                    log::info!("Backend sidecar is healthy at {}", url);
                    self.ready.send_replace(Some(BackendUrl { url: url.clone(), token: token.clone() }));
                } else if Instant::now() >= deadline {
                    self.kill().await;
                    return Err(format!("no healthy /health after {:?}", HEALTH_TIMEOUT));
                }
            }
            tokio::time::sleep(Duration::from_millis(if healthy { 500 } else { 100 })).await;
        }
    }

    /// Returns the exit status when the current process has exited (or kill() took it), and clears it.
    async fn exit_status(&self) -> Option<std::process::ExitStatus> {
        let mut slot = self.child.lock().await;
        match slot.as_mut().map(|c| c.try_wait()) {
            Some(Ok(None)) => None,
            Some(Ok(Some(status))) => {
                slot.take();
                Some(status)
            }
            _ => {
                slot.take();
                Some(std::process::ExitStatus::default())
            }
        }
    }

    /// SIGTERM to the process group, then SIGKILL after STOP_TIMEOUT.
    async fn kill(&self) {
        let Some(mut child) = self.child.lock().await.take() else {
            return;
        };
        if let Some(pid) = child.id() {
            let group = -(pid as libc::pid_t);
            // SAFETY: kill(2) on the process group of our own child, which we have not reaped yet.
            unsafe { libc::kill(group, libc::SIGTERM) };
            if tokio::time::timeout(STOP_TIMEOUT, child.wait()).await.is_err() {
                unsafe { libc::kill(group, libc::SIGKILL) };
            }
        }
        let _ = child.kill().await;
    }

    /// Stops the sidecar for good (app exit, update install).
    pub async fn stop(&self) {
        self.stopped.store(true, Ordering::SeqCst);
        self.ready.send_replace(None);
        self.kill().await;
    }

    pub async fn url(&self, wait: Duration) -> Result<BackendUrl, String> {
        let mut rx = self.ready.subscribe();
        let result = tokio::time::timeout(wait, rx.wait_for(|v| v.is_some())).await;
        match result {
            Ok(Ok(value)) => Ok(value.clone().expect("wait_for checked Some")),
            _ => Err("The backend is not running.".to_string()),
        }
    }
}

fn free_port() -> Result<u16, String> {
    // shortcut: the port is free when we look, but another process can take it before Python binds; the restart then picks a new one.
    std::net::TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .map_err(|e| format!("no free port: {}", e))
}

fn make_token() -> String {
    use rand::RngCore;
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

/// URL and bearer token of the running backend. Waits while the backend starts.
#[tauri::command]
pub async fn get_backend_url(state: State<'_, BackendSidecarState>) -> Result<BackendUrl, String> {
    state.url(HEALTH_TIMEOUT).await
}

/// Backend URL for a route; each segment is percent-encoded, so an id like "../x" stays 1 segment.
fn route_url(base: &str, segments: &[&str]) -> Result<url::Url, String> {
    let mut url = url::Url::parse(base).map_err(|e| e.to_string())?;
    url.path_segments_mut()
        .map_err(|_| "The backend URL has no path".to_string())?
        .clear()
        .extend(segments);
    Ok(url)
}

/// GET a JSON route of the backend from Rust (the frontend calls the backend with backendFetch()).
pub async fn get_json<R: tauri::Runtime>(app: &AppHandle<R>, segments: &[&str]) -> Result<serde_json::Value, String> {
    let sidecar = app
        .try_state::<BackendSidecarState>()
        .ok_or("The backend is not set up.")?;
    let backend = sidecar.url(HEALTH_TIMEOUT).await?;
    let response = reqwest::Client::new()
        .get(route_url(&backend.url, segments)?)
        .bearer_auth(&backend.token)
        .send()
        .await
        .map_err(|e| e.to_string())?;
    if !response.status().is_success() {
        return Err(format!("HTTP {}", response.status()));
    }
    response.json().await.map_err(|e| e.to_string())
}

/// Stops the backend before the updater replaces the app bundle. The new version starts it again.
#[tauri::command]
pub async fn prepare_for_update(state: State<'_, BackendSidecarState>) -> Result<(), String> {
    log::info!("Stopping the backend sidecar for an update");
    state.stop().await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    /// A fake backend: a Python HTTP server that answers /health only with the token from the env.
    fn fake_backend(dir: &std::path::Path, crash: bool) -> PathBuf {
        let log = dir.join("starts.log");
        let body = if crash {
            "exit 1".to_string()
        } else {
            r#"exec python3 -c '
import http.server, os, sys
port = int(sys.argv[sys.argv.index("--port") + 1])
token = os.environ["MEETILY_BACKEND_TOKEN"]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = self.headers.get("Authorization") == "Bearer " + token
        self.send_response(200 if ok else 401); self.end_headers()
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
' "$@""#
                .to_string()
        };
        let path = dir.join("backend");
        std::fs::write(&path, format!("#!/bin/sh\necho \"$$\" >> '{}'\n{}\n", log.display(), body)).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        path
    }

    fn starts(dir: &std::path::Path) -> Vec<i32> {
        std::fs::read_to_string(dir.join("starts.log"))
            .unwrap_or_default()
            .lines()
            .map(|l| l.parse().unwrap())
            .collect()
    }

    fn alive(pid: i32) -> bool {
        unsafe { libc::kill(pid, 0) == 0 }
    }

    #[tokio::test]
    async fn starts_gets_healthy_and_stops() {
        let dir = tempfile::tempdir().unwrap();
        let sidecar = BackendSidecar::new(fake_backend(dir.path(), false), None);
        let task = tokio::spawn(sidecar.clone().supervise());

        let backend = sidecar.url(Duration::from_secs(10)).await.unwrap();
        assert!(backend.url.starts_with("http://127.0.0.1:"));
        assert_eq!(backend.token.len(), 64);
        let pid = starts(dir.path())[0];
        assert!(alive(pid));

        sidecar.stop().await;
        tokio::time::timeout(Duration::from_secs(5), task).await.unwrap().unwrap();
        assert!(!alive(pid));
        assert!(sidecar.url(Duration::from_millis(50)).await.is_err());
        assert_eq!(starts(dir.path()).len(), 1);
    }

    #[tokio::test]
    async fn restarts_with_backoff_after_a_crash() {
        let dir = tempfile::tempdir().unwrap();
        let sidecar = BackendSidecar::new(fake_backend(dir.path(), true), None);
        let started = Instant::now();
        let task = tokio::spawn(sidecar.clone().supervise());
        while starts(dir.path()).len() < 3 && started.elapsed() < Duration::from_secs(15) {
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        // 3 starts with a backoff of 1 s, then 2 s, between them.
        assert_eq!(starts(dir.path()).len(), 3);
        assert!(started.elapsed() >= Duration::from_secs(3));
        sidecar.stop().await;
        tokio::time::timeout(Duration::from_secs(5), task).await.unwrap().unwrap();
        assert_eq!(starts(dir.path()).len(), 3);
    }

    #[test]
    fn route_url_encodes_each_segment() {
        let url = route_url("http://127.0.0.1:5000", &["meetings", "../settings/model", "metadata"]).unwrap();
        assert_eq!(url.as_str(), "http://127.0.0.1:5000/meetings/..%2Fsettings%2Fmodel/metadata");
        assert_eq!(route_url("http://127.0.0.1:5000", &["settings", "model"]).unwrap().path(), "/settings/model");
    }

    #[test]
    fn tokens_are_random_hex() {
        let (a, b) = (make_token(), make_token());
        assert_ne!(a, b);
        assert!(a.len() == 64 && a.chars().all(|c| c.is_ascii_hexdigit()));
    }
}
