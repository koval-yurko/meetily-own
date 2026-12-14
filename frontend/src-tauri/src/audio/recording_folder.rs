use std::path::Path;
use tauri::{AppHandle, Runtime};

use super::recording_preferences::load_recording_preferences;

/// True when `folder` exists and lies strictly inside `root` (never `root` itself).
fn folder_inside(folder: &Path, root: &Path) -> bool {
    match (folder.canonicalize(), root.canonicalize()) {
        (Ok(f), Ok(r)) => f != r && f.starts_with(&r),
        _ => false,
    }
}

/// Delete a recording folder, only when it is inside the configured save folder.
#[tauri::command]
pub async fn delete_recording_folder<R: Runtime>(
    app: AppHandle<R>,
    folder_path: String,
) -> Result<(), String> {
    let folder = Path::new(&folder_path);
    if !folder.exists() {
        return Ok(()); // nothing to delete
    }
    let prefs = load_recording_preferences(&app)
        .await
        .map_err(|e| format!("Failed to load preferences: {}", e))?;
    if !folder_inside(folder, &prefs.save_folder) {
        return Err("The recording folder is outside the recordings folder; not deleted.".into());
    }
    std::fs::remove_dir_all(folder).map_err(|e| format!("Could not delete the recording folder: {}", e))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn accepts_folder_inside_save_folder() {
        let root = tempfile::tempdir().unwrap();
        let sub = root.path().join("Meeting x");
        std::fs::create_dir(&sub).unwrap();
        assert!(folder_inside(&sub, root.path()));
    }

    #[test]
    fn refuses_folder_outside_save_folder() {
        let root = tempfile::tempdir().unwrap();
        let other = tempfile::tempdir().unwrap();
        assert!(!folder_inside(other.path(), root.path()));
        assert!(!folder_inside(&root.path().join("../escape"), root.path()));
        assert!(!folder_inside(root.path(), root.path()));
    }
}
