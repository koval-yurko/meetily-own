use log::{debug as log_debug, error as log_error, info as log_info, warn as log_warn};
use crate::utils::url_origin_for_log;
use serde::{Deserialize, Serialize};
use std::collections::HashMap;
use tauri::{AppHandle, Runtime};
use tauri_plugin_store::StoreExt;

use crate::{
    database::{
        models::MeetingModel,
        repositories::{
            setting::SettingsRepository,
        },
    },
    state::AppState,
};

// Hardcoded server URL
const APP_SERVER_URL: &str = "http://localhost:5167";

#[derive(Debug, Serialize, Deserialize)]
pub struct ApiResponse<T> {
    pub success: bool,
    pub data: Option<T>,
    pub error: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Meeting {
    pub id: String,
    pub title: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ProfileRequest {
    pub email: String,
    pub license_key: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SaveProfileRequest {
    pub id: String,
    pub email: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct UpdateProfileRequest {
    pub email: String,
    pub license_key: String,
    pub company: String,
    pub position: String,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct ModelConfig {
    pub provider: String,
    pub model: String,
    #[serde(rename = "whisperModel")]
    pub whisper_model: String,
    #[serde(rename = "apiKey")]
    pub api_key: Option<String>,
    #[serde(rename = "ollamaEndpoint")]
    pub ollama_endpoint: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct TranscriptConfig {
    pub provider: String,
    pub model: String,
    #[serde(rename = "apiKey")]
    pub api_key: Option<String>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct SaveMeetingSummaryRequest {
    pub meeting_id: String,
    pub summary: serde_json::Value,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct TranscriptSegment {
    pub id: String,
    pub text: String,
    pub timestamp: String,
    // NEW: Recording-relative timestamps for playback synchronization
    #[serde(skip_serializing_if = "Option::is_none")]
    pub audio_start_time: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub audio_end_time: Option<f64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub duration: Option<f64>,
}

#[derive(Debug, Serialize, Deserialize)]
pub struct Profile {
    pub id: String,
    pub name: Option<String>,
    pub email: String,
    pub license_key: String,
    pub company: Option<String>,
    pub position: Option<String>,
    pub created_at: String,
    pub updated_at: String,
    pub is_licensed: bool,
}

// Helper function to get auth token from store (optional)
#[allow(dead_code)]
async fn get_auth_token<R: Runtime>(app: &AppHandle<R>) -> Option<String> {
    let store = match app.store("store.json") {
        Ok(store) => store,
        Err(_) => return None,
    };

    match store.get("authToken") {
        Some(token) if token.as_str().is_some() => {
            log_info!("Auth token loaded from store");
            token.as_str().map(str::to_owned)
        }
        Some(_) => {
            log_warn!("Auth token in store is not a string");
            None
        }
        None => {
            log_warn!("No auth token found in store");
            None
        }
    }
}

// Helper function to get server address - now hardcoded
async fn get_server_address<R: Runtime>(_app: &AppHandle<R>) -> Result<String, String> {
    log_info!(
        "Using configured API origin={}",
        url_origin_for_log(APP_SERVER_URL)
    );
    Ok(APP_SERVER_URL.to_string())
}

// Generic API call function with optional authentication
fn reqwest_error_class(error: &reqwest::Error) -> &'static str {
    if error.is_timeout() {
        "timeout"
    } else if error.is_connect() {
        "connect"
    } else if error.is_status() {
        "status"
    } else if error.is_decode() {
        "decode"
    } else {
        "request"
    }
}
async fn make_api_request<R: Runtime, T: for<'de> Deserialize<'de>>(
    app: &AppHandle<R>,
    endpoint: &str,
    method: &str,
    body: Option<&str>,
    additional_headers: Option<HashMap<String, String>>,
    auth_token: Option<String>,
) -> Result<T, String> {
    let client = reqwest::Client::new();
    let server_url = get_server_address(app).await?;
    let url = format!("{}{}", server_url, endpoint);
    let origin = url_origin_for_log(&url);
    log_info!(
        "API request started; method={}, route={}, origin={}",
        method,
        endpoint.split('?').next().unwrap_or(endpoint),
        origin
    );

    let mut request = match method.to_uppercase().as_str() {
        "GET" => client.get(&url),
        "POST" => client.post(&url),
        "PUT" => client.put(&url),
        "DELETE" => client.delete(&url),
        _ => return Err(format!("Unsupported HTTP method: {}", method)),
    };

    if let Some(token) = auth_token {
        request = request.header("Authorization", format!("Bearer {}", token));
    } else {
        log_warn!("API request has no authorization token");
    }

    request = request.header("Content-Type", "application/json");
    if let Some(headers) = additional_headers {
        for (key, value) in headers {
            request = request.header(&key, &value);
        }
    }
    if let Some(body_str) = body {
        request = request.body(body_str.to_string());
    }

    let response = request.send().await.map_err(|error| {
        log_error!(
            "API request failed; method={}, route={}, origin={}, error_class={}",
            method,
            endpoint.split('?').next().unwrap_or(endpoint),
            origin,
            reqwest_error_class(&error)
        );
        format!("Request failed: {}", error)
    })?;
    let status = response.status();

    if !status.is_success() {
        let error_text = response
            .text()
            .await
            .unwrap_or_else(|_| "Unknown error".to_string());
        log_error!(
            "API response failed; method={}, route={}, origin={}, status={}, response_bytes={}",
            method,
            endpoint.split('?').next().unwrap_or(endpoint),
            origin,
            status,
            error_text.len()
        );
        return Err(format!("HTTP {}: {}", status, error_text));
    }

    let response_text = response.text().await.map_err(|error| {
        log_error!(
            "API response read failed; method={}, route={}, origin={}, error_class={}",
            method,
            endpoint.split('?').next().unwrap_or(endpoint),
            origin,
            reqwest_error_class(&error)
        );
        format!("Failed to read response: {}", error)
    })?;
    log_info!(
        "API response received; method={}, route={}, origin={}, status={}, response_bytes={}",
        method,
        endpoint.split('?').next().unwrap_or(endpoint),
        origin,
        status,
        response_text.len()
    );

    serde_json::from_str(&response_text).map_err(|error| {
        log_error!(
            "API response parse failed; method={}, route={}, origin={}, status={}, error_class=json",
            method,
            endpoint.split('?').next().unwrap_or(endpoint),
            origin,
            status
        );
        format!("Failed to parse JSON: {}", error)
    })
}

// API Commands for Tauri

#[tauri::command]
pub async fn api_get_profile<R: Runtime>(
    app: AppHandle<R>,
    email: String,
    license_key: String,
    auth_token: Option<String>,
) -> Result<Profile, String> {
    log_info!("Profile lookup requested; auth_present={}", auth_token.is_some());

    let profile_request = ProfileRequest { email, license_key };
    let body = serde_json::to_string(&profile_request).map_err(|e| e.to_string())?;

    make_api_request::<R, Profile>(&app, "/get-profile", "POST", Some(&body), None, auth_token)
        .await
}

#[tauri::command]
pub async fn api_save_profile<R: Runtime>(
    app: AppHandle<R>,
    id: String,
    email: String,
    auth_token: Option<String>,
) -> Result<serde_json::Value, String> {
    log_info!("Profile save requested; auth_present={}", auth_token.is_some());

    let save_request = SaveProfileRequest { id, email };
    let body = serde_json::to_string(&save_request).map_err(|e| e.to_string())?;

    make_api_request::<R, serde_json::Value>(
        &app,
        "/save-profile",
        "POST",
        Some(&body),
        None,
        auth_token,
    )
    .await
}

#[tauri::command]
pub async fn api_update_profile<R: Runtime>(
    app: AppHandle<R>,
    email: String,
    license_key: String,
    company: String,
    position: String,
    auth_token: Option<String>,
) -> Result<serde_json::Value, String> {
    log_info!("Profile update requested; auth_present={}", auth_token.is_some());

    let update_request = UpdateProfileRequest {
        email,
        license_key,
        company,
        position,
    };
    let body = serde_json::to_string(&update_request).map_err(|e| e.to_string())?;

    make_api_request::<R, serde_json::Value>(
        &app,
        "/update-profile",
        "POST",
        Some(&body),
        None,
        auth_token,
    )
    .await
}

/// Internal reads of the settings for the Rust transcription and recording code (Phases 3-4 move them).
/// The frontend reads and writes the settings through the Python backend (/settings).
pub async fn api_get_model_config<R: Runtime>(
    _app: AppHandle<R>,
    state: tauri::State<'_, AppState>,
    _auth_token: Option<String>,
) -> Result<Option<ModelConfig>, String> {
    log_info!("api_get_model_config called (native)");
    let pool = state.db_manager.pool();

    match SettingsRepository::get_model_config(pool).await {
        Ok(Some(config)) => {
            log_info!(
                "Model config loaded; provider={}, model={}, whisper_model={}, endpoint_configured={}",
                config.provider,
                config.model,
                config.whisper_model,
                config.ollama_endpoint.is_some()
            );
            match SettingsRepository::get_api_key(pool, &config.provider).await {
                Ok(api_key) => {
                    log_info!("Successfully retrieved model config and API key.");
                    Ok(Some(ModelConfig {
                        provider: config.provider,
                        model: config.model,
                        whisper_model: config.whisper_model,
                        api_key,
                        ollama_endpoint: config.ollama_endpoint,
                    }))
                }
                Err(e) => {
                    log_error!(
                        "Failed to get API key for provider {}: {}",
                        &config.provider,
                        e
                    );
                    Err(e.to_string())
                }
            }
        }
        Ok(None) => {
            log_warn!("⚠️ No model config found in database - database may be empty or settings table not initialized");
            Ok(None)
        }
        Err(e) => {
            log_error!("❌ Failed to get model config from database: {}", e);
            Err(e.to_string())
        }
    }
}

pub async fn api_get_transcript_config<R: Runtime>(
    _app: AppHandle<R>,
    state: tauri::State<'_, AppState>,
    _auth_token: Option<String>,
) -> Result<Option<TranscriptConfig>, String> {
    log_info!("api_get_transcript_config called (native)");
    let pool = state.db_manager.pool();

    match SettingsRepository::get_transcript_config(pool).await {
        Ok(Some(config)) => {
            log_info!(
                "Found transcript config: provider={}, model={}",
                &config.provider,
                &config.model
            );
            match SettingsRepository::get_transcript_api_key(pool, &config.provider).await {
                Ok(api_key) => {
                    log_info!("Successfully retrieved transcript config and API key.");
                    Ok(Some(TranscriptConfig {
                        provider: config.provider,
                        model: config.model,
                        api_key,
                    }))
                }
                Err(e) => {
                    log_error!(
                        "Failed to get transcript API key for provider {}: {}",
                        &config.provider,
                        e
                    );
                    Err(e.to_string())
                }
            }
        }
        Ok(None) => {
            log_info!("No transcript config found, returning default.");
            Ok(Some(TranscriptConfig {
                provider: "parakeet".to_string(),
                model: crate::config::DEFAULT_PARAKEET_MODEL.to_string(),
                api_key: None,
            }))
        }
        Err(e) => {
            log_error!("Failed to get transcript config: {}", e);
            Err(e.to_string())
        }
    }
}

/// Opens the meeting's recording folder in the system file explorer
#[tauri::command]
pub async fn open_meeting_folder<R: Runtime>(
    _app: AppHandle<R>,
    state: tauri::State<'_, AppState>,
    meeting_id: String,
) -> Result<(), String> {
    log_info!("open_meeting_folder called for meeting_id: {}", meeting_id);

    let pool = state.db_manager.pool();

    // Get meeting with folder_path
    let meeting: Option<MeetingModel> = sqlx::query_as(
        "SELECT id, title, created_at, updated_at, folder_path FROM meetings WHERE id = ?",
    )
    .bind(&meeting_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| format!("Database error: {}", e))?;

    match meeting {
        Some(m) => {
            if let Some(folder_path) = m.folder_path {
                log_info!("Opening meeting folder; meeting_id={}", meeting_id);

                // Verify folder exists
                let path = std::path::Path::new(&folder_path);
                if !path.exists() {
                    log_warn!("Meeting folder path does not exist; meeting_id={}", meeting_id);
                    return Err(format!("Recording folder not found: {}", folder_path));
                }

                // Open folder based on OS
                #[cfg(target_os = "macos")]
                {
                    std::process::Command::new("open")
                        .arg(&folder_path)
                        .spawn()
                        .map_err(|e| format!("Failed to open folder: {}", e))?;
                }

                #[cfg(target_os = "windows")]
                {
                    std::process::Command::new("explorer")
                        .arg(&folder_path)
                        .spawn()
                        .map_err(|e| format!("Failed to open folder: {}", e))?;
                }

                #[cfg(target_os = "linux")]
                {
                    std::process::Command::new("xdg-open")
                        .arg(&folder_path)
                        .spawn()
                        .map_err(|e| format!("Failed to open folder: {}", e))?;
                }

                log_info!("Meeting folder opened; meeting_id={}", meeting_id);
                Ok(())
            } else {
                log_warn!("Meeting {} has no folder_path set", meeting_id);
                Err("Recording folder path not available for this meeting".to_string())
            }
        }
        None => {
            log_warn!("Meeting not found: {}", meeting_id);
            Err("Meeting not found".to_string())
        }
    }
}

// Simple test command to check backend connectivity
#[tauri::command]
pub async fn test_backend_connection<R: Runtime>(
    app: AppHandle<R>,
    auth_token: Option<String>,
) -> Result<String, String> {
    log_debug!("Testing backend connection...");

    let client = reqwest::Client::new();
    let server_url = get_server_address(&app).await?;

    log_debug!("Testing connection to origin={}", url_origin_for_log(&server_url));

    let mut request = client.get(&format!("{}/docs", server_url));

    if let Some(token) = auth_token {
        request = request.header("Authorization", format!("Bearer {}", token));
    }

    match request.send().await {
        Ok(response) => {
            let status = response.status();
            log_debug!("Backend responded with status: {}", status);
            Ok(format!("Backend is reachable. Status: {}", status))
        }
        Err(e) => {
            log_debug!(
                "Backend connection failed; error_class={}",
                reqwest_error_class(&e)
            );
            Err(format!("Failed to connect to backend: {}", e))
        }
    }
}

#[tauri::command]
pub async fn debug_backend_connection<R: Runtime>(app: AppHandle<R>) -> Result<String, String> {
    log_debug!("=== DEBUG: Testing backend connection ===");

    // Test 1: Check server address from store
    let server_url = match get_server_address(&app).await {
        Ok(url) => {
            log_debug!("Configured backend origin={}", url_origin_for_log(&url));
            url
        }
        Err(e) => {
            log_error!("Failed to resolve configured backend origin");
            return Err(format!("Failed to get server URL: {}", e));
        }
    };

    // Test 2: Make a simple HTTP request to the backend
    let client = reqwest::Client::new();
    let test_url = format!("{}/docs", server_url); // Try the docs endpoint which should be public

    log_debug!("Testing connection to origin={}", url_origin_for_log(&test_url));

    match client.get(&test_url).send().await {
        Ok(response) => {
            let status = response.status();
            log_debug!("✓ Backend responded with status: {}", status);
            Ok(format!(
                "Backend connection successful! Status: {}, URL: {}",
                status, server_url
            ))
        }
        Err(e) => {
            log_error!(
                "Backend connection failed; error_class={}",
                reqwest_error_class(&e)
            );
            Err(format!("Backend connection failed: {}", e))
        }
    }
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
        // This feature uses ShellExecute on Windows, not cmd /C start.
        #[cfg(windows)]
        let result = open::that_detached(url.as_str());
        #[cfg(not(windows))]
        let result = open::that(url.as_str());
        result.map_err(|error| format!("Failed to open URL: {error}"))
    })
    .await
    .map_err(|error| format!("Failed to open URL: {error}"))?
}

// ===== CUSTOM OPENAI API COMMANDS =====

/// Tests the connection to a custom OpenAI-compatible endpoint
/// Makes a minimal request to verify the endpoint is reachable and responds correctly
#[tauri::command]
pub async fn api_test_custom_openai_connection<R: Runtime>(
    _app: AppHandle<R>,
    endpoint: String,
    api_key: Option<String>,
    model: String,
) -> Result<serde_json::Value, String> {
    let endpoint_origin = url_origin_for_log(&endpoint);
    log_info!(
        "Custom OpenAI connection test requested; endpoint_origin={}, model={}",
        endpoint_origin,
        model
    );

    if !endpoint.starts_with("http://") && !endpoint.starts_with("https://") {
        return Err("Endpoint must start with http:// or https://".to_string());
    }

    let url = format!("{}/chat/completions", endpoint.trim_end_matches('/'));
    let test_request = serde_json::json!({
        "model": model,
        "messages": [{"role": "user", "content": "Hi"}],
        "max_tokens": 5
    });
    let client = reqwest::Client::builder()
        .timeout(std::time::Duration::from_secs(30))
        .build()
        .map_err(|error| format!("Failed to create HTTP client: {}", error))?;
    let mut request = client
        .post(&url)
        .header("Content-Type", "application/json")
        .json(&test_request);

    if let Some(key) = api_key.filter(|key| !key.trim().is_empty()) {
        request = request.header("Authorization", format!("Bearer {}", key));
    }

    match request.send().await {
        Ok(response) => {
            let status = response.status();
            let response_text = response.text().await.unwrap_or_default();
            log_info!(
                "Custom OpenAI connection response; endpoint_origin={}, status={}, response_bytes={}",
                endpoint_origin,
                status,
                response_text.len()
            );

            if status.is_success() {
                match serde_json::from_str::<serde_json::Value>(&response_text) {
                    Ok(json) if json
                        .get("choices")
                        .and_then(serde_json::Value::as_array)
                        .and_then(|choices| choices.first())
                        .and_then(|choice| choice.get("message"))
                        .and_then(|message| {
                            message
                                .get("content")
                                .or_else(|| message.get("reasoning_content"))
                        })
                        .is_some() =>
                    {
                        log_info!(
                            "Custom OpenAI connection validated; endpoint_origin={}, status={}",
                            endpoint_origin,
                            status
                        );
                        Ok(serde_json::json!({
                            "status": "success",
                            "message": "Connection successful and response validated",
                            "http_status": status.as_u16()
                        }))
                    }
                    Ok(_) => {
                        log_warn!(
                            "Custom OpenAI response is not compatible; endpoint_origin={}, status={}",
                            endpoint_origin,
                            status
                        );
                        Err("Endpoint is reachable but doesn't appear to be OpenAI-compatible. Response is missing 'choices' array or 'message.content' / 'message.reasoning_content' field.".to_string())
                    }
                    Err(error) => {
                        log_warn!(
                            "Custom OpenAI response is invalid JSON; endpoint_origin={}, status={}",
                            endpoint_origin,
                            status
                        );
                        Err(format!("Endpoint is reachable but returned invalid JSON: {}. Response: {}", error, response_text))
                    }
                }
            } else {
                log_warn!(
                    "Custom OpenAI connection failed; endpoint_origin={}, status={}",
                    endpoint_origin,
                    status
                );
                Err(format!("Connection failed with status {}: {}", status, response_text))
            }
        }
        Err(error) => {
            log_error!(
                "Custom OpenAI connection request failed; endpoint_origin={}, error_class={}",
                endpoint_origin,
                reqwest_error_class(&error)
            );
            if error.is_timeout() {
                Err("Connection timed out. Please check the endpoint URL.".to_string())
            } else if error.is_connect() {
                Err("Could not connect to endpoint. Please verify the URL is correct and the server is running.".to_string())
            } else {
                Err(format!("Connection failed: {}", error))
            }
        }
    }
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
