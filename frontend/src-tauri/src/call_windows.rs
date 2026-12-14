//! Meeting-detection start and end windows: non-activating panels over the call (spike 4, examples/prompt_window_probe.rs).
//! Never shows or focuses the main window.
use crate::audio::detection_flow::{DetectionFlow, FlowAction};
use crate::audio::meeting_detection::CallEvent;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use tauri::{AppHandle, Manager, Runtime, WebviewUrl, WebviewWindowBuilder};
use tauri_nspanel::{tauri_panel, CollectionBehavior, ManagerExt, PanelLevel, StyleMask, WebviewWindowExt};

const START: &str = "call-start";
const END: &str = "call-end";

tauri_panel! {
    panel!(PromptPanel {
        config: {
            can_become_key_window: true,
            becomes_key_only_if_needed: true,
            can_become_main_window: false,
            is_floating_panel: true
        }
    })
}

#[derive(Default)]
pub struct CallFlow {
    flow: Mutex<DetectionFlow>,
    /// Set by the detector's stop: only that save opens the end window, a manual stop does not (spec 5.2).
    auto_stopped: AtomicBool,
}

/// Spawns the call detector and runs the flow's actions. Call once in `setup`, after `manage(CallFlow)`.
pub fn start_detection<R: Runtime>(app: &AppHandle<R>) {
    crate::audio::meeting_detector::spawn_meeting_detector(app.clone(), |app, event: CallEvent, name| {
        // IS_RECORDING stays true while a stop is still running.
        let active = tauri::async_runtime::block_on(crate::audio::recording_commands::is_recording());
        let actions = with_flow(app, |f| f.on_call(&event, active));
        run_actions(app, actions, &name);
    });
}

/// Every recording start (recording_commands.rs): an open start window closes.
pub fn recording_started<R: Runtime>(app: &AppHandle<R>) {
    let actions = with_flow(app, |f| f.on_recording_started_elsewhere());
    run_actions(app, actions, "");
}

/// Every recording stop and every failed start: the detected recording is over.
pub fn recording_stopped<R: Runtime>(app: &AppHandle<R>) {
    with_flow(app, |f| f.on_recording_stopped());
}

fn with_flow<R: Runtime, T: Default>(app: &AppHandle<R>, f: impl FnOnce(&mut DetectionFlow) -> T) -> T {
    match app.try_state::<CallFlow>() {
        Some(state) => f(&mut state.flow.lock().unwrap_or_else(|e| e.into_inner())),
        None => T::default(),
    }
}

// Runs outside the flow lock: closing and stopping must not hold it.
fn run_actions<R: Runtime>(app: &AppHandle<R>, actions: Vec<FlowAction>, name: &str) {
    for action in actions {
        match action {
            FlowAction::ShowStart { app_bundle } => {
                log::info!("Meeting detection: asking to record the call in {app_bundle}");
                open_start_window(app, name);
            }
            FlowAction::CloseStart => close_call_window(app, START),
            FlowAction::StopDetected => {
                log::info!("Meeting detection: the call ended, stopping the detected recording");
                app.state::<CallFlow>().auto_stopped.store(true, Ordering::SeqCst);
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    if let Err(e) = crate::recording_control::stop_recording_and_save(&app).await {
                        log::error!("Meeting detection: stopping the detected recording failed: {e}");
                        app.state::<CallFlow>().auto_stopped.store(false, Ordering::SeqCst);
                    }
                });
            }
        }
    }
}

fn prompt_url(pairs: &[(&str, Option<&str>)]) -> String {
    let mut query = url::form_urlencoded::Serializer::new(String::new());
    for (key, value) in pairs {
        if let Some(value) = value {
            query.append_pair(key, value);
        }
    }
    format!("call-prompt?{}", query.finish())
}

pub fn open_start_window<R: Runtime>(app: &AppHandle<R>, name: &str) {
    open_panel(app, START, prompt_url(&[("mode", Some("start")), ("name", Some(name))]));
}

pub fn open_end_window<R: Runtime>(
    app: &AppHandle<R>,
    meeting_id: Option<&str>,
    folder_path: Option<&str>,
    title: &str,
    error: Option<&str>,
) {
    let url = prompt_url(&[
        ("mode", Some("end")),
        ("meetingId", meeting_id),
        ("folderPath", folder_path),
        ("title", Some(title)),
        ("error", error),
    ]);
    open_panel(app, END, url);
}

fn open_panel<R: Runtime>(app: &AppHandle<R>, label: &'static str, path: String) {
    if let Some(window) = app.get_webview_window(label) {
        // A second end window while one is open: show the newer meeting in the same panel.
        match window.url().and_then(|base| base.join(&format!("/{path}")).map_err(tauri::Error::InvalidUrl)) {
            Ok(url) => {
                if let Err(e) = window.navigate(url) {
                    log::error!("Cannot update the {label} window: {e}");
                }
            }
            Err(e) => log::error!("Cannot update the {label} window: {e}"),
        }
        return;
    }
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| m.size().width as f64 / m.scale_factor() - 380.0)
        .unwrap_or(100.0);
    let window = match WebviewWindowBuilder::new(app, label, WebviewUrl::App(path.into()))
        .title("Meetily-Own")
        .inner_size(360.0, 110.0)
        .position(x, 40.0)
        .decorations(false)
        .resizable(false)
        .always_on_top(true)
        .visible_on_all_workspaces(true)
        .skip_taskbar(true)
        .focused(false)
        // Without this, the first click on the not-key window only activates it and the button misses it.
        .accept_first_mouse(true)
        .visible(false)
        .build()
    {
        Ok(window) => window,
        Err(e) => return log::error!("Cannot open the {label} window: {e}"),
    };
    let result = app.run_on_main_thread(move || {
        let panel = match window.to_panel::<PromptPanel<R>>() {
            Ok(panel) => panel,
            Err(e) => return log::error!("Cannot make the {label} window a panel: {e}"),
        };
        if let Err(e) = panel.add_style_mask(StyleMask::empty().nonactivating_panel().into()) {
            log::error!("Cannot make the {label} panel non-activating: {e:?}");
        }
        panel.set_collection_behavior(
            CollectionBehavior::new()
                .can_join_all_spaces()
                .full_screen_auxiliary()
                .stationary()
                .ignores_cycle()
                .into(),
        );
        panel.set_level(PanelLevel::Status.value());
        panel.show();
    });
    if let Err(e) = result {
        log::error!("Cannot show the {label} window: {e}");
    }
}

/// Closes a call window. A panel must go back to its window class before `close()`, or AppKit throws (spike 4).
pub fn close_call_window<R: Runtime>(app: &AppHandle<R>, label: &str) {
    let handle = app.clone();
    let label = label.to_string();
    let result = app.run_on_main_thread(move || {
        let window = match handle.get_webview_panel(&label) {
            Ok(panel) => panel.to_window(),
            // Not a panel (the conversion failed): a plain window closes safely.
            Err(_) => handle.get_webview_window(&label),
        };
        if let Some(window) = window {
            if let Err(e) = window.close() {
                log::error!("Cannot close the {label} window: {e}");
            }
        }
    });
    if let Err(e) = result {
        log::error!("Cannot close a call window: {e}");
    }
}

#[tauri::command]
pub async fn call_prompt_start<R: Runtime>(app: AppHandle<R>, name: String) {
    if !with_flow(&app, |f| f.on_start_clicked()) {
        return; // a second click, or the call already ended
    }
    close_call_window(&app, START);
    let name = name.trim();
    crate::recording_control::start_recording_in_main_window(&app, (!name.is_empty()).then_some(name), true);
}

#[tauri::command]
pub async fn call_prompt_cancel<R: Runtime>(app: AppHandle<R>) {
    with_flow(&app, |f| f.on_cancel());
    close_call_window(&app, START);
}

/// The pencil: the only moment the start panel takes the keyboard.
#[tauri::command]
pub async fn call_prompt_begin_edit<R: Runtime>(app: AppHandle<R>) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Ok(panel) = handle.get_webview_panel(START) {
            panel.make_key_window();
        }
    });
}

#[tauri::command]
pub async fn call_prompt_close_end<R: Runtime>(app: AppHandle<R>) {
    close_call_window(&app, END);
}

/// The main window saved a detected recording (useRecordingStop.ts); `meeting_id` is None when the save failed.
#[tauri::command]
pub async fn detected_meeting_saved<R: Runtime>(
    app: AppHandle<R>,
    meeting_id: Option<String>,
    folder_path: Option<String>,
    title: String,
    error: Option<String>,
) {
    let auto_stopped = app
        .try_state::<CallFlow>()
        .is_some_and(|s| s.auto_stopped.swap(false, Ordering::SeqCst));
    if !auto_stopped {
        log::info!("Detected recording stopped by hand: no end window");
        return;
    }
    open_end_window(&app, meeting_id.as_deref(), folder_path.as_deref(), &title, error.as_deref());
}

#[cfg(test)]
mod tests {
    use super::prompt_url;

    #[test]
    fn prompt_url_encodes_values_and_skips_missing_ones() {
        let url = prompt_url(&[("mode", Some("end")), ("meetingId", None), ("title", Some("Q&A = 1/2 #3"))]);
        assert_eq!(url, "call-prompt?mode=end&title=Q%26A+%3D+1%2F2+%233");
    }
}
