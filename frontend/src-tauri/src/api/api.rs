//! Native helpers that open folders and URLs. All data goes through the Python backend (backendFetch()).

use log::{info as log_info, warn as log_warn};
use tauri::{AppHandle, Manager};

fn open_folder(path: &std::path::Path) -> Result<(), String> {
    std::process::Command::new("open")
        .arg(path)
        .spawn()
        .map(|_| ())
        .map_err(|e| format!("Failed to open folder: {}", e))
}

/// Opens the meeting's recording folder in Finder. The folder path comes from the backend, not from the WebView.
#[tauri::command]
pub async fn open_meeting_folder(app: AppHandle, meeting_id: String) -> Result<(), String> {
    let meta = crate::backend_sidecar::get_json(&app, &["meetings", &meeting_id, "metadata"]).await?;
    let Some(folder_path) = meta.get("folder_path").and_then(|v| v.as_str()) else {
        log_warn!("Meeting {} has no folder_path set", meeting_id);
        return Err("Recording folder path not available for this meeting".to_string());
    };
    let path = std::path::Path::new(folder_path);
    if !path.is_dir() {
        log_warn!("Meeting folder path does not exist; meeting_id={}", meeting_id);
        return Err(format!("Recording folder not found: {}", folder_path));
    }
    open_folder(path)?;
    log_info!("Meeting folder opened; meeting_id={}", meeting_id);
    Ok(())
}

/// Opens the app data folder (the database and the backend's files) in Finder.
#[tauri::command]
pub async fn open_database_folder(app: AppHandle) -> Result<(), String> {
    let dir = app
        .path()
        .app_data_dir()
        .map_err(|e| format!("Failed to get app data dir: {}", e))?;
    std::fs::create_dir_all(&dir).map_err(|e| format!("Failed to create directory: {}", e))?;
    open_folder(&dir)
}

fn parse_external_url(raw: &str) -> Result<url::Url, String> {
    let url = url::Url::parse(raw).map_err(|_| "Invalid external URL".to_string())?;
    if url.scheme() != "https" || url.host_str().is_none() {
        return Err("Only HTTPS external URLs are allowed".to_string());
    }
    Ok(url)
}

#[tauri::command]
pub async fn open_external_url(url: String) -> Result<(), String> {
    let url = parse_external_url(&url)?;
    // Desktop launchers can wait for a browser; never run them on an async worker.
    tauri::async_runtime::spawn_blocking(move || {
        let result = open::that(url.as_str());
        result.map_err(|error| format!("Failed to open URL: {error}"))
    })
    .await
    .map_err(|error| format!("Failed to open URL: {error}"))?
}

#[cfg(test)]
mod external_url_tests {
    use super::parse_external_url;

    #[test]
    fn external_url_preserves_https_query_parameters_and_escapes() {
        let raw = "https://example.invalid/path?a=1&b=2&literal=%25PATH%25#section";
        let url = parse_external_url(raw).unwrap();
        assert_eq!(url.as_str(), raw);
        assert_eq!(url.query_pairs().collect::<Vec<_>>(), [
            ("a".into(), "1".into()),
            ("b".into(), "2".into()),
            ("literal".into(), "%PATH%".into()),
        ]);
    }

    #[test]
    fn external_url_rejects_invalid_urls_and_non_https_schemes() {
        for raw in [
            "", "not a URL", "/relative", "//example.invalid", "https://",
            "http://example.invalid", "javascript:alert(1)", "data:text/html,test",
            "file:///C:/Windows/System32/cmd.exe", "mailto:test@example.invalid",
        ] {
            assert!(parse_external_url(raw).is_err(), "accepted {raw:?}");
        }
    }
}
