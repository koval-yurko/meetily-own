//! Start and stop shared by the tray and meeting detection. Never shows or focuses the main window.
use crate::audio::recording_commands::StopOutcome;
use crate::tray::{set_tray_state, update_tray_menu_async, RecordingState};
use tauri::{AppHandle, Emitter, Manager, Runtime};

/// JS run in the main webview: set the auto-start keys, then navigate to `/`.
/// Already on `/`: an event starts it instead, since a reload would abort a save still running there (useRecordingStart.ts).
/// On another page during a save it only sets the keys: the save opens `/` when done (useRecordingStop.ts, auto-start.ts beginSave).
fn auto_start_script(title: Option<&str>, detected: bool) -> String {
    let mut js = String::from("sessionStorage.setItem('autoStartRecording', 'true');");
    if let Some(title) = title {
        // serde_json escapes quotes and newlines so user text cannot break out of the string.
        let title = serde_json::to_string(title).unwrap_or_else(|_| "\"\"".into());
        js.push_str(&format!("sessionStorage.setItem('autoStartMeetingTitle', {title});"));
    }
    if detected {
        js.push_str("sessionStorage.setItem('autoStartDetected', 'true');");
    }
    js.push_str("if (window.location.pathname === '/') window.dispatchEvent(new Event('meetily-auto-start')); else if (!(window.__meetilySavesInProgress > 0)) window.location.assign('/');");
    js
}

pub fn start_recording_in_main_window<R: Runtime>(app: &AppHandle<R>, title: Option<&str>, detected: bool) {
    // Immediately show starting state
    set_tray_state(app, RecordingState::Starting);

    log::info!("Starting recording in the main window (detected: {})", detected);
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.eval(auto_start_script(title, detected));
    }
}

/// Only a stop that really stopped the recording runs `on_stopped`, before `emit`: the save the emit starts sees its mark.
fn run_on_stopped(result: &Result<StopOutcome, String>, on_stopped: impl FnOnce(), emit: impl FnOnce()) {
    if matches!(result, Ok(StopOutcome::Stopped)) {
        on_stopped();
        emit();
    }
}

/// `on_stopped` runs only when this call stopped the recording (not when another stop already runs).
pub async fn stop_recording_and_save<R: Runtime>(
    app: &AppHandle<R>,
    on_stopped: impl FnOnce(),
) -> Result<StopOutcome, String> {
    // Immediately show stopping state
    set_tray_state(app, RecordingState::Stopping);
    log::info!("Stopping recording...");

    // Generate save path (same as RecordingControls.tsx)
    let data_dir = match app.path().app_data_dir() {
        Ok(dir) => dir,
        Err(e) => {
            log::error!("Failed to get app data dir: {}", e);
            update_tray_menu_async(app).await;
            return Err(e.to_string());
        }
    };

    let timestamp = chrono::Local::now().format("%Y-%m-%dT%H-%M-%S").to_string();
    let save_path = data_dir.join(format!("recording-{}.wav", timestamp));

    let stop_result = crate::audio::recording_commands::stop_recording(
        app.clone(),
        crate::audio::recording_commands::RecordingArgs {
            save_path: save_path.to_string_lossy().to_string(),
        },
    )
    .await;

    run_on_stopped(&stop_result, on_stopped, || {
        log::info!("Recording stopped");
        // Trigger frontend post-processing via event (works from any page)
        // (SQLite save, navigation, analytics)
        if let Err(e) = app.emit("recording-stop-complete", true) {
            log::error!("Failed to emit recording-stop-complete event: {}", e);
        }
    });
    match stop_result {
        Ok(StopOutcome::Stopped) => Ok(StopOutcome::Stopped),
        Ok(StopOutcome::AlreadyStopping) => Ok(StopOutcome::AlreadyStopping),
        Ok(StopOutcome::NotActive) => {
            update_tray_menu_async(app).await;
            Ok(StopOutcome::NotActive)
        }
        Err(e) => {
            log::error!("Failed to stop recording: {}", e);
            // Revert tray state on error
            update_tray_menu_async(app).await;
            Err(e.to_string())
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{auto_start_script, run_on_stopped, StopOutcome};

    #[test]
    fn title_is_escaped_as_a_js_string() {
        let js = auto_start_script(Some("a\"b');alert(1);//\nc"), true);
        assert!(js.contains(r#"'autoStartMeetingTitle', "a\"b');alert(1);//\nc""#));
        assert!(js.contains("autoStartDetected"));
        assert!(!auto_start_script(None, false).contains("autoStartMeetingTitle"));
        // On `/` the page is not reloaded: the save of the previous recording keeps running.
        assert!(js.contains("dispatchEvent(new Event('meetily-auto-start'))"));
    }

    #[test]
    fn another_page_is_not_left_while_a_save_runs_there() {
        let js = auto_start_script(None, true);
        assert!(js.contains("else if (!(window.__meetilySavesInProgress > 0)) window.location.assign('/');"));
        assert_eq!(js.matches("location.assign").count(), 1);
    }

    #[test]
    fn only_a_real_stop_marks_and_the_mark_comes_before_the_emit() {
        let order = std::cell::RefCell::new(Vec::new());
        run_on_stopped(&Ok(StopOutcome::Stopped), || order.borrow_mut().push("mark"), || order.borrow_mut().push("emit"));
        assert_eq!(*order.borrow(), ["mark", "emit"]);
        for outcome in [Ok(StopOutcome::AlreadyStopping), Ok(StopOutcome::NotActive), Err("failed".to_string())] {
            run_on_stopped(&outcome, || panic!("marked {outcome:?}"), || panic!("emitted {outcome:?}"));
        }
    }
}
