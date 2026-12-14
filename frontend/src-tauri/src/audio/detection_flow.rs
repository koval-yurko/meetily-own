//! Pure rules for the meeting-detection prompt and the auto-stop of a detected recording.
//! The caller holds this in a Mutex and runs the returned actions.

use super::meeting_detection::CallEvent;
use std::time::{Duration, Instant};

/// A detected start that has not become a recording by then is dropped (the main webview never started it).
/// Longer than the previous recording's save (up to 60 s transcript wait + save), which the new start waits for.
pub const PENDING_START_TIMEOUT: Duration = Duration::from_secs(120);

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FlowAction {
    ShowStart { app_bundle: String },
    CloseStart,
    /// `detected_for` is cleared before the stop runs; the caller does not retry a failed stop.
    StopDetected,
}

#[derive(Debug, Default)]
pub struct DetectionFlow {
    prompt_for: Option<String>,
    detected_for: Option<String>,
    /// When Start was clicked, until the recording starts: a start that never arrives expires.
    start_clicked_at: Option<Instant>,
    /// The call ended before the detected start became a recording: stop it as soon as it starts.
    stop_when_started: bool,
}

impl DetectionFlow {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn on_call(&mut self, event: &CallEvent, recording_active: bool) -> Vec<FlowAction> {
        match event {
            CallEvent::Started { app_bundle, .. } => {
                if recording_active || self.prompt_for.is_some() || self.detected_for.is_some() {
                    return vec![];
                }
                self.prompt_for = Some(app_bundle.clone());
                vec![FlowAction::ShowStart { app_bundle: app_bundle.clone() }]
            }
            CallEvent::Ended { app_bundle } => {
                if self.prompt_for.as_ref() == Some(app_bundle) {
                    self.prompt_for = None;
                    vec![FlowAction::CloseStart]
                } else if self.detected_for.as_ref() == Some(app_bundle) && self.start_clicked_at.is_some() && !recording_active {
                    self.stop_when_started = true;
                    vec![]
                } else if self.detected_for.as_ref() == Some(app_bundle) {
                    self.detected_for = None;
                    vec![FlowAction::StopDetected]
                } else {
                    vec![]
                }
            }
        }
    }

    /// The prompt's app becomes the detected recording. False for a stale click (no prompt open): start nothing.
    pub fn on_start_clicked(&mut self, now: Instant) -> bool {
        if self.prompt_for.is_none() {
            return false;
        }
        self.detected_for = self.prompt_for.take();
        self.start_clicked_at = Some(now);
        true
    }

    /// True when a detected start did not become a recording within `after`: it is dropped so prompts show again.
    pub fn expire_pending_start(&mut self, now: Instant, after: Duration) -> bool {
        match self.start_clicked_at {
            Some(at) if now.duration_since(at) >= after => {
                self.start_clicked_at = None;
                self.detected_for = None;
                self.stop_when_started = false;
                true
            }
            _ => false,
        }
    }

    /// Closes the prompt for this call only.
    pub fn on_cancel(&mut self) {
        self.prompt_for = None;
    }

    /// Any stop (tray, main window, auto) clears the detected state.
    pub fn on_recording_stopped(&mut self) {
        self.detected_for = None;
        self.start_clicked_at = None;
        self.stop_when_started = false;
    }

    /// A manual start closes an open prompt; a detected start whose call already ended stops.
    pub fn on_recording_started_elsewhere(&mut self) -> Vec<FlowAction> {
        self.start_clicked_at = None; // also called for the detected start itself
        let mut actions = vec![];
        if self.prompt_for.take().is_some() {
            actions.push(FlowAction::CloseStart);
        }
        if std::mem::take(&mut self.stop_when_started) {
            self.detected_for = None;
            actions.push(FlowAction::StopDetected);
        }
        actions
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn started(b: &str) -> CallEvent {
        CallEvent::Started { app_bundle: b.into(), app_name: "Call" }
    }
    fn ended(b: &str) -> CallEvent {
        CallEvent::Ended { app_bundle: b.into() }
    }
    fn show(b: &str) -> FlowAction {
        FlowAction::ShowStart { app_bundle: b.into() }
    }

    #[test]
    fn call_start_shows_prompt_when_idle() {
        let mut f = DetectionFlow::new();
        assert_eq!(f.on_call(&started("zoom"), false), vec![show("zoom")]);
    }

    #[test]
    fn no_prompt_while_recording() {
        let mut f = DetectionFlow::new();
        assert_eq!(f.on_call(&started("zoom"), true), vec![]);
    }

    #[test]
    fn second_call_while_prompt_open_shows_nothing() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        assert_eq!(f.on_call(&started("teams"), false), vec![]);
    }

    #[test]
    fn call_end_closes_open_start_window() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        assert_eq!(f.on_call(&ended("zoom"), false), vec![FlowAction::CloseStart]);
    }

    #[test]
    fn cancel_then_end_does_nothing() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_cancel();
        assert_eq!(f.on_call(&ended("zoom"), false), vec![]);
    }

    #[test]
    fn detected_recording_stops_at_its_call_end() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        assert_eq!(f.on_call(&ended("zoom"), true), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn other_app_end_does_not_stop() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        assert_eq!(f.on_call(&ended("teams"), true), vec![]);
    }

    #[test]
    fn manual_stop_before_call_end_means_no_auto_stop() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        f.on_recording_stopped();
        assert_eq!(f.on_call(&ended("zoom"), false), vec![]);
    }

    #[test]
    fn manual_recording_while_prompt_open_closes_it() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        assert_eq!(f.on_recording_started_elsewhere(), vec![FlowAction::CloseStart]);
        assert_eq!(f.on_call(&ended("zoom"), true), vec![]);
    }

    #[test]
    fn stale_start_click_keeps_detected_recording() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        assert!(f.on_start_clicked(Instant::now()));
        assert!(!f.on_start_clicked(Instant::now()));
        assert_eq!(f.on_call(&ended("zoom"), true), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn pending_start_expires_without_a_recording() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(t0);
        assert!(!f.expire_pending_start(t0 + PENDING_START_TIMEOUT - Duration::from_secs(1), PENDING_START_TIMEOUT));
        assert!(f.expire_pending_start(t0 + PENDING_START_TIMEOUT, PENDING_START_TIMEOUT));
        assert_eq!(f.on_call(&started("teams"), false), vec![show("teams")]);
    }

    #[test]
    fn started_recording_does_not_expire() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(t0);
        f.on_recording_started_elsewhere();
        assert!(!f.expire_pending_start(t0 + PENDING_START_TIMEOUT * 2, PENDING_START_TIMEOUT));
        assert_eq!(f.on_call(&ended("zoom"), true), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn no_prompt_while_detected_start_is_pending() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        assert_eq!(f.on_call(&started("teams"), false), vec![]);
    }

    #[test]
    fn pending_start_outlasts_the_longest_save_wait() {
        // useRecordingStop.ts waits up to 60 s for transcripts, then saves.
        assert!(PENDING_START_TIMEOUT > Duration::from_secs(65));
    }

    #[test]
    fn call_end_while_start_pending_stops_the_recording_once_it_starts() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        assert_eq!(f.on_call(&ended("zoom"), false), vec![]);
        assert_eq!(f.on_recording_started_elsewhere(), vec![FlowAction::StopDetected]);
        assert_eq!(f.on_recording_started_elsewhere(), vec![]); // a later start is not stopped
    }

    #[test]
    fn expired_pending_start_forgets_the_stop() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(t0);
        f.on_call(&ended("zoom"), false);
        assert!(f.expire_pending_start(t0 + PENDING_START_TIMEOUT, PENDING_START_TIMEOUT));
        assert_eq!(f.on_recording_started_elsewhere(), vec![]);
    }
}
