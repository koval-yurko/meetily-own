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

/// Only the folder shown in the end window may go, so another webview cannot delete other recordings.
fn may_delete(end_window_folder: Option<&str>, folder: &str) -> Result<(), String> {
    if end_window_folder == Some(folder) {
        Ok(())
    } else {
        Err("Only the recording of the ended call can be deleted here.".into())
    }
}

/// Delete the end window's recording folder, only when it is inside the configured save folder.
#[tauri::command]
pub async fn delete_recording_folder<R: Runtime>(
    app: AppHandle<R>,
    folder_path: String,
) -> Result<(), String> {
    let prefs = load_recording_preferences(&app)
        .await
        .map_err(|e| format!("Failed to load preferences: {}", e))?;
    may_delete(crate::call_windows::end_window_folder(&app).as_deref(), &folder_path)?;
    remove_if_inside(Path::new(&folder_path), &prefs.save_folder)?;
    crate::call_windows::forget_end_window_folder(&app);
    Ok(())
}

/// Ok when the folder does not exist (nothing to delete); Err, deleting nothing, when it is outside `root`.
fn remove_if_inside(folder: &Path, root: &Path) -> Result<(), String> {
    if !folder.exists() {
        return Ok(());
    }
    if !folder_inside(folder, root) {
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
        let parent = tempfile::tempdir().unwrap();
        let root = parent.path().join("root");
        std::fs::create_dir_all(parent.path().join("escape")).unwrap();
        std::fs::create_dir(&root).unwrap();
        let other = tempfile::tempdir().unwrap();
        assert!(!folder_inside(other.path(), &root));
        assert!(!folder_inside(&root.join("../escape"), &root)); // exists, resolves outside
        assert!(!folder_inside(&root, &root));
    }

    #[test]
    fn only_the_end_window_folder_may_be_deleted() {
        assert!(may_delete(Some("/rec/Zoom call"), "/rec/Zoom call").is_ok());
        assert!(may_delete(Some("/rec/Zoom call"), "/rec/Other").is_err());
        assert!(may_delete(None, "/rec/Zoom call").is_err());
    }

    #[test]
    fn missing_folder_is_ok() {
        let root = tempfile::tempdir().unwrap();
        assert!(remove_if_inside(&root.path().join("gone"), root.path()).is_ok());
    }

    #[test]
    fn outside_folder_is_refused_and_kept() {
        let root = tempfile::tempdir().unwrap();
        let other = tempfile::tempdir().unwrap();
        assert!(remove_if_inside(other.path(), root.path()).is_err());
        assert!(other.path().exists());
        assert!(remove_if_inside(root.path(), root.path()).is_err());
        assert!(root.path().exists());
    }

    #[test]
    fn inside_folder_is_removed() {
        let root = tempfile::tempdir().unwrap();
        let sub = root.path().join("Meeting x");
        std::fs::create_dir(&sub).unwrap();
        std::fs::write(sub.join("a.mp4"), b"x").unwrap();
        assert!(remove_if_inside(&sub, root.path()).is_ok());
        assert!(!sub.exists());
    }

    #[cfg(unix)]
    #[test]
    fn symlink_out_of_root_is_refused_and_target_kept() {
        let root = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        let link = root.path().join("link");
        std::os::unix::fs::symlink(outside.path(), &link).unwrap();
        assert!(!folder_inside(&link, root.path()));
        assert!(remove_if_inside(&link, root.path()).is_err());
        assert!(outside.path().exists());
    }
}
