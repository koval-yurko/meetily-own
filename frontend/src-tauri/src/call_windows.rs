//! Meeting-detection start and end windows: non-activating panels over the call (spike 4, examples/prompt_window_probe.rs).
//! Never shows or focuses the main window.
use crate::audio::detection_flow::{DetectionFlow, FlowAction, PENDING_START_TIMEOUT};
use crate::audio::meeting_detection::CallEvent;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager, Runtime, WebviewUrl, WebviewWindow, WebviewWindowBuilder};
use tauri_nspanel::{tauri_panel, CollectionBehavior, ManagerExt, PanelLevel, StyleMask, WebviewWindowExt};

const END: &str = "call-end";
const STOP_ASK: &str = "call-stop-ask";
/// A recording stopped because its call ended before it started: give the start time to finish its setup first.
const STOP_AFTER_START_DELAY: Duration = Duration::from_secs(3);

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
    /// Each start window gets a new label, so a new prompt never reuses a window that is still closing.
    start_label: Mutex<String>,
    start_count: AtomicU32,
    /// The folder of the meeting in the open end window: the only folder Discard may delete.
    end_folder: Mutex<Option<String>>,
    /// Bumped by every recording start: a delayed stop runs only for the recording it was meant for.
    starts: AtomicU32,
}

/// The delayed stop of a start whose call already ended: skip it when a newer recording started or none runs.
fn should_run_delayed_stop(captured: u32, current: u32, recording: bool) -> bool {
    captured == current && recording
}

/// The call is over when the end window opens, so it takes the keyboard for the name; the start window never does on open.
fn takes_focus_on_open(label: &str) -> bool {
    label == END
}

/// The end window opens under the start window's place, so a new start window never hides it.
fn panel_y(label: &str) -> f64 {
    if label == END { 160.0 } else { 40.0 }
}

/// The folder shown in the end window (delete_recording_folder).
pub fn end_window_folder<R: Runtime>(app: &AppHandle<R>) -> Option<String> {
    app.try_state::<CallFlow>().and_then(|s| s.end_folder.lock().unwrap_or_else(|e| e.into_inner()).clone())
}

pub fn forget_end_window_folder<R: Runtime>(app: &AppHandle<R>) {
    if let Some(s) = app.try_state::<CallFlow>() {
        *s.end_folder.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }
}

/// The detector's stop: `auto_stopped` is set only by the callback the stop runs when it really stopped the recording,
/// so a manual stop already running opens no end window (spec 5.2).
async fn detected_stop<'a, Fut: std::future::Future>(
    auto_stopped: &'a AtomicBool,
    stop: impl FnOnce(Box<dyn FnOnce() + Send + 'a>) -> Fut,
) -> Fut::Output {
    stop(Box::new(move || auto_stopped.store(true, Ordering::SeqCst))).await
}

fn current_start_label<R: Runtime>(app: &AppHandle<R>) -> Option<String> {
    app.try_state::<CallFlow>().map(|s| s.start_label.lock().unwrap_or_else(|e| e.into_inner()).clone())
}

/// Spawns the call detector and runs the flow's actions. Call once in `setup`, after `manage(CallFlow)`.
pub fn start_detection<R: Runtime>(app: &AppHandle<R>) {
    crate::audio::meeting_detector::spawn_meeting_detector(
        app.clone(),
        |app, event: CallEvent, name| {
            // IS_RECORDING stays true while a stop is still running.
            let active = tauri::async_runtime::block_on(crate::audio::recording_commands::is_recording());
            let actions = with_flow(app, |f| f.on_call(&event, active));
            run_actions(app, actions, &name);
        },
        |app| {
            let now = Instant::now();
            let actions = with_flow(app, |f| f.on_tick(now, crate::audio::speech_clock::silent_for(now)));
            run_actions(app, actions, "");
        },
    );
}

/// Every recording start (recording_commands.rs): an open start window closes; a start whose call already ended stops.
pub fn recording_started<R: Runtime>(app: &AppHandle<R>) {
    let starts = |app: &AppHandle<R>| app.try_state::<CallFlow>().map_or(0, |s| s.starts.load(Ordering::SeqCst));
    let captured = app.try_state::<CallFlow>().map_or(0, |s| s.starts.fetch_add(1, Ordering::SeqCst).wrapping_add(1));
    let (stop, actions): (Vec<_>, Vec<_>) =
        with_flow(app, |f| f.on_recording_started_elsewhere()).into_iter().partition(|a| *a == FlowAction::StopDetected);
    run_actions(app, actions, "");
    if !stop.is_empty() {
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            tokio::time::sleep(STOP_AFTER_START_DELAY).await;
            let recording = crate::audio::recording_commands::is_recording().await;
            if should_run_delayed_stop(captured, starts(&app), recording) {
                run_actions(&app, stop, "");
            }
        });
    }
}

/// Every recording stop and every failed start: the detected recording is over.
pub fn recording_stopped<R: Runtime>(app: &AppHandle<R>) {
    let actions = with_flow(app, |f| f.on_recording_stopped());
    run_actions(app, actions, "");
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
            FlowAction::CloseStart => {
                if let Some(label) = current_start_label(app) {
                    close_call_window(app, &label);
                }
            }
            FlowAction::StopDetected => {
                log::info!("Meeting detection: the call ended, stopping the detected recording");
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    let flow = app.state::<CallFlow>();
                    let stop = |mark| crate::recording_control::stop_recording_and_save(&app, mark);
                    match detected_stop(&flow.auto_stopped, stop).await {
                        Err(e) => log::error!("Meeting detection: stopping the detected recording failed: {e}"),
                        Ok(outcome) => log::info!("Meeting detection: stop outcome {outcome:?}"),
                    }
                });
            }
            FlowAction::ShowStopAsk => {
                log::info!("Meeting detection: the call of a manual recording ended, asking to stop");
                open_panel(app, STOP_ASK.to_string(), prompt_url(&[("mode", Some("stop"))]));
            }
            FlowAction::CloseStopAsk => close_call_window(app, STOP_ASK),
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
    let Some(state) = app.try_state::<CallFlow>() else { return };
    let label = format!("call-start-{}", state.start_count.fetch_add(1, Ordering::SeqCst));
    *state.start_label.lock().unwrap_or_else(|e| e.into_inner()) = label.clone();
    open_panel(app, label, prompt_url(&[("mode", Some("start")), ("name", Some(name))]));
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
    open_panel(app, END.to_string(), url);
}

fn open_panel<R: Runtime>(app: &AppHandle<R>, label: String, path: String) {
    if let Some(window) = app.get_webview_window(&label) {
        // A second end window while one is open: the newer meeting replaces it; a rename typed in the first is dropped (that meeting stays saved).
        match window.url().and_then(|base| base.join(&format!("/{path}")).map_err(tauri::Error::InvalidUrl)) {
            Ok(url) => {
                if let Err(e) = window.navigate(url) {
                    log::error!("Cannot update the {label} window: {e}");
                }
            }
            Err(e) => log::error!("Cannot update the {label} window: {e}"),
        }
        if takes_focus_on_open(&label) {
            make_key(app, label);
        }
        return;
    }
    let x = app
        .primary_monitor()
        .ok()
        .flatten()
        .map(|m| m.size().width as f64 / m.scale_factor() - 380.0)
        .unwrap_or(100.0);
    let window = match WebviewWindowBuilder::new(app, &label, WebviewUrl::App(path.into()))
        .title("Meetily-Own")
        .inner_size(360.0, 110.0)
        .position(x, panel_y(&label))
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
        if takes_focus_on_open(&label) {
            panel.make_key_window();
        }
    });
    if let Err(e) = result {
        log::error!("Cannot show a call window: {e}");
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

// The start-window commands act on the calling window's own label.
/// A detected start failed in the hidden main window, where an alert would show nothing: tell the user with a system notification.
#[tauri::command]
pub fn detected_start_failed<R: Runtime>(app: AppHandle<R>) {
    use tauri_plugin_notification::NotificationExt;
    if let Err(e) = app.notification().builder().title("Meetily-Own").body("Meetily could not start recording the call.").show() {
        log::warn!("Meeting detection: could not show the start-failure notification: {}", e);
    }
}

#[tauri::command]
pub async fn call_prompt_start<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>, name: String) {
    if !with_flow(&app, |f| f.on_start_clicked(Instant::now())) {
        return; // a second click, or the call already ended
    }
    close_call_window(&app, window.label());
    let name = name.trim();
    crate::recording_control::start_recording_in_main_window(&app, (!name.is_empty()).then_some(name), true);
    tauri::async_runtime::spawn(async move {
        tokio::time::sleep(PENDING_START_TIMEOUT).await;
        if with_flow(&app, |f| f.expire_pending_start(Instant::now(), PENDING_START_TIMEOUT)) {
            log::warn!("Meeting detection: the detected recording did not start; prompts show again");
            crate::tray::update_tray_menu_async(&app).await; // leave the "Starting" tray state
        }
    });
}

#[tauri::command]
pub async fn call_prompt_cancel<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>) {
    with_flow(&app, |f| f.on_cancel());
    close_call_window(&app, window.label());
}

/// The pencil: the only moment the start panel takes the keyboard.
#[tauri::command]
pub async fn call_prompt_begin_edit<R: Runtime>(app: AppHandle<R>, window: WebviewWindow<R>) {
    make_key(&app, window.label().to_string());
}

fn make_key<R: Runtime>(app: &AppHandle<R>, label: String) {
    let handle = app.clone();
    let _ = app.run_on_main_thread(move || {
        if let Ok(panel) = handle.get_webview_panel(&label) {
            panel.make_key_window();
        }
    });
}

/// The "Stop recording?" card: `choice` is "stop", "keep" (ask again in 5 min) or "close" (no more questions).
#[tauri::command]
pub async fn call_prompt_stop_ask<R: Runtime>(app: AppHandle<R>, choice: String) -> Result<(), String> {
    close_call_window(&app, STOP_ASK);
    match choice.as_str() {
        "stop" => {
            // A manual recording: no end window (auto_stopped stays false); recording_stopped resets the flow.
            crate::recording_control::stop_recording_and_save(&app, || {}).await?;
        }
        "keep" => with_flow(&app, |f| f.on_stop_ask_keep_going(Instant::now())),
        "close" => with_flow(&app, |f| f.on_stop_ask_closed()),
        other => return Err(format!("Unknown stop card choice: {other}")),
    }
    Ok(())
}

#[tauri::command]
pub async fn call_prompt_close_end<R: Runtime>(app: AppHandle<R>) {
    forget_end_window_folder(&app); // a kept meeting's folder is no longer deletable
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
    if let Some(s) = app.try_state::<CallFlow>() {
        *s.end_folder.lock().unwrap_or_else(|e| e.into_inner()) = folder_path.clone();
    }
    open_end_window(&app, meeting_id.as_deref(), folder_path.as_deref(), &title, error.as_deref());
}

#[cfg(test)]
mod tests {
    use super::{detected_stop, panel_y, prompt_url, should_run_delayed_stop, takes_focus_on_open};
    use std::sync::atomic::{AtomicBool, Ordering};

    #[test]
    fn the_detected_stop_marks_only_through_the_stop_callback() {
        let auto_stopped = AtomicBool::new(false);
        // Another stop already runs: the detector's stop never calls the mark, so nothing is marked (no pre-set).
        let seen = tauri::async_runtime::block_on(detected_stop(&auto_stopped, |_mark| async {
            auto_stopped.load(Ordering::SeqCst)
        }));
        assert!(!seen);
        assert!(!auto_stopped.load(Ordering::SeqCst));
        tauri::async_runtime::block_on(detected_stop(&auto_stopped, |mark| async move { mark() }));
        assert!(auto_stopped.load(Ordering::SeqCst));
    }

    #[test]
    fn delayed_stop_spares_a_newer_or_stopped_recording() {
        assert!(should_run_delayed_stop(3, 3, true));
        assert!(!should_run_delayed_stop(3, 4, true)); // a newer recording started within the delay
        assert!(!should_run_delayed_stop(3, 3, false)); // already stopped by hand
    }

    #[test]
    fn end_window_opens_below_the_start_window() {
        // The start panel is 110 pt high at y 40: the end panel starts under it.
        assert!(panel_y("call-end") >= panel_y("call-start-0") + 110.0);
    }

    #[test]
    fn only_the_end_window_takes_focus_on_open() {
        assert!(takes_focus_on_open("call-end"));
        assert!(!takes_focus_on_open("call-start-0"));
    }

    #[test]
    fn prompt_url_encodes_values_and_skips_missing_ones() {
        let url = prompt_url(&[("mode", Some("end")), ("meetingId", None), ("title", Some("Q&A = 1/2 #3"))]);
        assert_eq!(url, "call-prompt?mode=end&title=Q%26A+%3D+1%2F2+%233");
    }
}
