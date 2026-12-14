//! Pure rules for the meeting-detection prompt and the auto-stop of a detected recording.
//! The caller holds this in a Mutex and runs the returned actions.

use super::meeting_detection::CallEvent;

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
    pub fn on_start_clicked(&mut self) -> bool {
        if self.prompt_for.is_none() {
            return false;
        }
        self.detected_for = self.prompt_for.take();
        true
    }

    /// Closes the prompt for this call only.
    pub fn on_cancel(&mut self) {
        self.prompt_for = None;
    }

    /// Any stop (tray, main window, auto) clears the detected state.
    pub fn on_recording_stopped(&mut self) {
        self.detected_for = None;
    }

    /// A manual start closes an open prompt.
    pub fn on_recording_started_elsewhere(&mut self) -> Vec<FlowAction> {
        if self.prompt_for.take().is_some() {
            vec![FlowAction::CloseStart]
        } else {
            vec![]
        }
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
        f.on_start_clicked();
        assert_eq!(f.on_call(&ended("zoom"), true), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn other_app_end_does_not_stop() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked();
        assert_eq!(f.on_call(&ended("teams"), true), vec![]);
    }

    #[test]
    fn manual_stop_before_call_end_means_no_auto_stop() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked();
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
        assert!(f.on_start_clicked());
        assert!(!f.on_start_clicked());
        assert_eq!(f.on_call(&ended("zoom"), true), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn no_prompt_while_detected_start_is_pending() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked();
        assert_eq!(f.on_call(&started("teams"), false), vec![]);
    }
}
