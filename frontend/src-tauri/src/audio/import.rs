// Audio file import: the file dialog and the validation stay in Rust (Tauri dialog plugin).
// The import job itself (ffmpeg, batch STT, meeting and transcript writes) runs in the Python
// sidecar: POST /imports (python-backend/src/meetily_backend/transcription_jobs.py).

use anyhow::{anyhow, Result};
use log::{error, info};
use serde::{Deserialize, Serialize};
use std::path::Path;
use tauri::{AppHandle, Runtime};
use tauri_plugin_dialog::DialogExt;

use super::constants::AUDIO_EXTENSIONS;

/// Maximum file size: 20GB (prevents OOM and excessive processing time)
const MAX_FILE_SIZE_BYTES: u64 = 20 * 1024 * 1024 * 1024; // 20GB

/// Information about a selected audio file
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AudioFileInfo {
    pub path: String,
    pub filename: String,
    pub duration_seconds: f64,
    pub size_bytes: u64,
    pub format: String,
}

/// Validate an audio file and return its info using metadata-only approach
/// Falls back to full decode if metadata is unavailable
pub fn validate_audio_file(path: &Path) -> Result<AudioFileInfo> {
    // Check file exists
    if !path.exists() {
        return Err(anyhow!("File does not exist: {}", path.display()));
    }

    // Check extension
    let extension = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_lowercase())
        .unwrap_or_default();

    if !AUDIO_EXTENSIONS.contains(&extension.as_str()) {
        return Err(anyhow!(
            "Unsupported format: .{}. Supported: {}",
            extension,
            AUDIO_EXTENSIONS.join(", ")
        ));
    }

    // Get file size
    let metadata = std::fs::metadata(path)
        .map_err(|e| anyhow!("Cannot read file: {}", e))?;
    let size_bytes = metadata.len();

    // Check file size limit
    if size_bytes > MAX_FILE_SIZE_BYTES {
        return Err(anyhow!(
            "File too large: {:.2}GB. Maximum supported size is {}GB",
            size_bytes as f64 / (1024.0 * 1024.0 * 1024.0),
            MAX_FILE_SIZE_BYTES / (1024 * 1024 * 1024)
        ));
    }

    // Get filename without extension for title
    let filename = path
        .file_stem()
        .and_then(|s| s.to_str())
        .unwrap_or("Imported Audio")
        .to_string();

    let duration_seconds = probe_audio_duration(path)?;

    Ok(AudioFileInfo {
        path: path.to_string_lossy().to_string(),
        filename,
        duration_seconds,
        size_bytes,
        format: extension.to_uppercase(),
    })
}

/// Reads the duration with the bundled ffmpeg, the same program that converts the file for the
/// import job (python-backend transcription_jobs.py). So every file the import can convert passes.
fn probe_audio_duration(path: &Path) -> Result<f64> {
    let ffmpeg = super::ffmpeg::find_ffmpeg_path()
        .ok_or_else(|| anyhow!("FFmpeg was not found. Reinstall the app."))?;
    // `ffmpeg -i <file>` without an output prints the streams and the duration, then exits with 1.
    let output = std::process::Command::new(ffmpeg)
        .args(["-hide_banner", "-nostdin", "-i"])
        .arg(path)
        .output()
        .map_err(|e| anyhow!("Could not run FFmpeg: {}", e))?;
    parse_probe(&String::from_utf8_lossy(&output.stderr))
}

/// The duration from ffmpeg's stream listing; an error when the file has no audio stream.
fn parse_probe(text: &str) -> Result<f64> {
    if text.contains("Invalid data found when processing input") || !text.contains("Audio:") {
        return Err(anyhow!("This file has no audio that can be imported."));
    }
    let value = text
        .split("Duration: ")
        .nth(1)
        .and_then(|rest| rest.split(',').next())
        .ok_or_else(|| anyhow!("The audio length could not be read."))?;
    let parts: Vec<f64> = value.trim().split(':').filter_map(|p| p.parse().ok()).collect();
    match parts.as_slice() {
        [h, m, s] => Ok(h * 3600.0 + m * 60.0 + s),
        _ => Err(anyhow!("The audio length could not be read.")),
    }
}

// ============================================================================
// Tauri Commands
// ============================================================================

/// Select an audio file and validate it
#[tauri::command]
pub async fn select_and_validate_audio_command<R: Runtime>(
    app: AppHandle<R>,
) -> Result<Option<AudioFileInfo>, String> {
    info!("Opening file dialog for audio import");

    // Use spawn_blocking to avoid blocking async runtime
    let app_clone = app.clone();
    let file_path = tokio::task::spawn_blocking(move || {
        app_clone
            .dialog()
            .file()
            .add_filter("Audio Files", &AUDIO_EXTENSIONS.iter().map(|s| *s).collect::<Vec<_>>())
            .blocking_pick_file()
    })
    .await
    .map_err(|e| format!("File dialog task failed: {}", e))?;

    match file_path {
        Some(path) => {
            let path_str = path.to_string();
            info!("User selected a file to import");

            let checked = tokio::task::spawn_blocking(move || validate_audio_file(Path::new(&path_str)))
                .await
                .map_err(|e| e.to_string())?;
            match checked {
                Ok(info) => Ok(Some(info)),
                Err(e) => {
                    error!("Validation failed: {}", e);
                    Err(e.to_string())
                }
            }
        }
        None => {
            info!("User cancelled file selection");
            Ok(None)
        }
    }
}

/// Validate an audio file from a given path (for drag-drop)
#[tauri::command]
pub async fn validate_audio_file_command(path: String) -> Result<AudioFileInfo, String> {
    info!("Validating audio file");
    tokio::task::spawn_blocking(move || validate_audio_file(Path::new(&path)))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_audio_extensions() {
        assert!(AUDIO_EXTENSIONS.contains(&"mp4"));
        assert!(AUDIO_EXTENSIONS.contains(&"wav"));
        assert!(AUDIO_EXTENSIONS.contains(&"mp3"));
        assert!(!AUDIO_EXTENSIONS.contains(&"txt"));
    }

    #[test]
    fn parse_probe_reads_the_duration_and_needs_an_audio_stream() {
        let m4a = "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.m4a':\n  Duration: 00:01:02.50, start: 0.000000, bitrate: 66 kb/s\n  Stream #0:0[0x1](und): Audio: aac (LC) (mp4a / 0x6134706D), 22050 Hz, mono, fltp, 64 kb/s";
        assert_eq!(parse_probe(m4a).unwrap(), 62.5);
        let video_only = "Input #0, mov,mp4: from 'v.mp4':\n  Duration: 00:00:05.00, start: 0.0\n  Stream #0:0: Video: h264";
        assert!(parse_probe(video_only).unwrap_err().to_string().contains("no audio"));
        let garbage = "x.m4a: Invalid data found when processing input";
        assert!(parse_probe(garbage).unwrap_err().to_string().contains("no audio"));
    }

    /// The bundled or PATH ffmpeg (the tests need it, as incremental_saver's do).
    fn ffmpeg() -> std::path::PathBuf {
        crate::audio::ffmpeg::find_ffmpeg_path().expect("ffmpeg on the PATH")
    }

    #[test]
    fn an_aac_m4a_that_symphonia_refused_is_accepted() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("meeting.m4a");
        let ok = std::process::Command::new(ffmpeg())
            .args(["-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-c:a", "aac"])
            .arg(&file)
            .status()
            .unwrap()
            .success();
        assert!(ok);
        let info = validate_audio_file(&file).unwrap();
        assert!((info.duration_seconds - 3.0).abs() < 0.2, "{}", info.duration_seconds);
        assert_eq!(info.format, "M4A");

        // `say --file-format=m4af` writes the M4A of the bug report (macOS only).
        let said = dir.path().join("say.m4a");
        if std::process::Command::new("say").args(["--file-format=m4af", "-o"]).arg(&said).arg("test").status().map(|s| s.success()).unwrap_or(false) {
            assert!(validate_audio_file(&said).unwrap().duration_seconds > 0.0);
        }
    }

    #[test]
    fn a_non_audio_file_with_an_audio_name_gets_a_clear_error() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("notes.m4a");
        std::fs::write(&file, b"these are meeting notes, not audio").unwrap();
        let error = validate_audio_file(&file).unwrap_err().to_string();
        assert_eq!(error, "This file has no audio that can be imported.");
    }

    #[test]
    fn test_validate_audio_file_nonexistent() {
        let result = validate_audio_file(Path::new("/nonexistent/file.mp4"));
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("does not exist"));
    }

    #[test]
    fn test_validate_audio_file_wrong_extension() {
        // Create a temporary file with wrong extension
        let temp_dir = std::env::temp_dir();
        let temp_file = temp_dir.join("test_audio.txt");
        let _ = std::fs::write(&temp_file, b"dummy content");

        let result = validate_audio_file(&temp_file);
        assert!(result.is_err());
        assert!(result.unwrap_err().to_string().contains("Unsupported format"));

        // Cleanup
        let _ = std::fs::remove_file(temp_file);
    }
}
