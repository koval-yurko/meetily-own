//! Pure rules for the meeting-detection prompt, the auto-stop of a detected recording and the
//! "Stop recording?" card of a manual recording. The caller holds this in a Mutex and runs the returned actions.
//! Stop rules: docs/research/yogurt-comparison.md §5.

use super::meeting_detection::CallEvent;
use std::time::{Duration, Instant};

/// A detected start that has not become a recording by then is dropped (the main webview never started it).
/// Longer than the previous recording's save (up to 60 s transcript wait + save), which the new start waits for.
pub const PENDING_START_TIMEOUT: Duration = Duration::from_secs(120);
/// After the call app released the microphone, the recording ends only after this long without speech:
/// Zoom can release the microphone on mute while the others still talk.
pub const CALL_SILENCE: Duration = Duration::from_secs(60);
/// "Keep going" on the stop card: ask again after this long.
pub const ASK_AGAIN_AFTER: Duration = Duration::from_secs(300);

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FlowAction {
    ShowStart { app_bundle: String },
    CloseStart,
    /// `detected_for` is cleared before the stop runs; the caller does not retry a failed stop.
    StopDetected,
    /// Ask "Stop recording?" for a manual recording whose call ended.
    ShowStopAsk,
    CloseStopAsk,
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq)]
enum Ask {
    #[default]
    Ready,
    Open,
    SnoozedUntil(Instant),
    /// Closed with X: no more questions for this recording.
    Never,
}

#[derive(Debug, Default)]
pub struct DetectionFlow {
    prompt_for: Option<String>,
    detected_for: Option<String>,
    /// When Start was clicked, until the recording starts: a start that never arrives expires.
    start_clicked_at: Option<Instant>,
    /// The call ended before the detected start became a recording: stop it as soon as it starts.
    stop_when_started: bool,
    /// The user cancelled the prompt of this app's call: the same call coming back after a mute asks nothing.
    dismissed: Option<String>,
    /// Apps whose call start was reported and that did not end yet (none while "Detect calls" is off).
    live_calls: Vec<String>,
    /// A call that was on the microphone during the recording ended: the recording waits for a quiet minute.
    call_over: Option<String>,
    ask: Ask,
}

impl DetectionFlow {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn on_call(&mut self, event: &CallEvent, recording_active: bool) -> Vec<FlowAction> {
        match event {
            CallEvent::Started { app_bundle, resumed, .. } => {
                if !self.live_calls.contains(app_bundle) {
                    self.live_calls.push(app_bundle.clone());
                }
                let mut actions = vec![];
                if self.call_over.as_ref() == Some(app_bundle) {
                    // The call came back (unmute): the recording goes on.
                    self.call_over = None;
                    if self.ask == Ask::Open {
                        self.ask = Ask::Ready;
                        actions.push(FlowAction::CloseStopAsk);
                    }
                }
                if self.dismissed.as_ref() == Some(app_bundle) {
                    if *resumed {
                        return actions;
                    }
                    self.dismissed = None;
                }
                if recording_active || self.prompt_for.is_some() || self.detected_for.is_some() {
                    return actions;
                }
                self.prompt_for = Some(app_bundle.clone());
                actions.push(FlowAction::ShowStart { app_bundle: app_bundle.clone() });
                actions
            }
            CallEvent::Ended { app_bundle } => {
                let was_live = self.live_calls.iter().position(|b| b == app_bundle).map(|i| self.live_calls.remove(i)).is_some();
                if self.prompt_for.as_ref() == Some(app_bundle) {
                    self.prompt_for = None;
                    vec![FlowAction::CloseStart]
                } else if self.detected_for.as_ref() == Some(app_bundle) && self.start_clicked_at.is_some() && !recording_active {
                    self.stop_when_started = true;
                    vec![]
                } else if self.detected_for.as_ref() == Some(app_bundle)
                    || (was_live && self.detected_for.is_none() && recording_active)
                {
                    self.call_over = Some(app_bundle.clone());
                    vec![]
                } else {
                    vec![]
                }
            }
        }
    }

    /// Each second. `silent_for`: time since the last speech of the recording (None: no recording yet).
    /// A detected recording stops after a quiet minute; a manual one asks.
    pub fn on_tick(&mut self, now: Instant, silent_for: Option<Duration>) -> Vec<FlowAction> {
        let Some(app) = &self.call_over else { return vec![] };
        if !silent_for.is_some_and(|s| s >= CALL_SILENCE) {
            return vec![];
        }
        if self.detected_for.as_ref() == Some(app) {
            self.detected_for = None;
            self.call_over = None;
            return vec![FlowAction::StopDetected];
        }
        match self.ask {
            Ask::Ready => {}
            Ask::SnoozedUntil(t) if now >= t => {}
            _ => return vec![],
        }
        self.ask = Ask::Open;
        vec![FlowAction::ShowStopAsk]
    }

    /// "Keep going" on the stop card.
    pub fn on_stop_ask_keep_going(&mut self, now: Instant) {
        self.ask = Ask::SnoozedUntil(now + ASK_AGAIN_AFTER);
    }

    /// X on the stop card.
    pub fn on_stop_ask_closed(&mut self) {
        self.ask = Ask::Never;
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
        self.dismissed = self.prompt_for.take();
    }

    /// Any stop (tray, main window, auto, stop card) clears the recording's state and closes an open stop card.
    pub fn on_recording_stopped(&mut self) -> Vec<FlowAction> {
        self.detected_for = None;
        self.start_clicked_at = None;
        self.stop_when_started = false;
        self.call_over = None;
        if std::mem::take(&mut self.ask) == Ask::Open { vec![FlowAction::CloseStopAsk] } else { vec![] }
    }

    /// A manual start closes an open prompt; a detected start whose call already ended stops.
    pub fn on_recording_started_elsewhere(&mut self) -> Vec<FlowAction> {
        self.start_clicked_at = None; // also called for the detected start itself
        self.call_over = None;
        let mut actions = vec![];
        if std::mem::take(&mut self.ask) == Ask::Open {
            actions.push(FlowAction::CloseStopAsk);
        }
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
        CallEvent::Started { app_bundle: b.into(), app_name: "Call", resumed: false }
    }
    fn resumed(b: &str) -> CallEvent {
        CallEvent::Started { app_bundle: b.into(), app_name: "Call", resumed: true }
    }
    const QUIET: Option<Duration> = Some(CALL_SILENCE);
    const TALK: Option<Duration> = Some(Duration::from_secs(5));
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
        assert_eq!(f.on_call(&ended("zoom"), true), vec![]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![FlowAction::StopDetected]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]); // once
    }

    #[test]
    fn other_app_end_does_not_stop() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        assert_eq!(f.on_call(&ended("teams"), true), vec![]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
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
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![FlowAction::StopDetected]);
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
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(t0, QUIET), vec![FlowAction::StopDetected]);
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

    /// A detected recording whose call app is back on the microphone after the start.
    fn detected_recording() -> DetectionFlow {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_start_clicked(Instant::now());
        f.on_recording_started_elsewhere();
        f
    }

    #[test]
    fn detected_recording_waits_for_a_quiet_minute() {
        let mut f = detected_recording();
        f.on_call(&ended("zoom"), true);
        // The others still talk while Zoom has the microphone released (a long mute).
        assert_eq!(f.on_tick(Instant::now(), TALK), vec![]);
        assert_eq!(f.on_tick(Instant::now(), Some(CALL_SILENCE - Duration::from_secs(1))), vec![]);
        assert_eq!(f.on_tick(Instant::now(), None), vec![]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn unmute_cancels_the_pending_stop() {
        let mut f = detected_recording();
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_call(&resumed("zoom"), true), vec![]); // no prompt while recording
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
        // The real end later still stops.
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![FlowAction::StopDetected]);
    }

    #[test]
    fn manual_recording_asks_after_its_call_ends_and_never_stops() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        assert_eq!(f.on_call(&started("zoom"), true), vec![]);
        assert_eq!(f.on_call(&ended("zoom"), true), vec![]);
        assert_eq!(f.on_tick(t0, TALK), vec![]);
        assert_eq!(f.on_tick(t0, QUIET), vec![FlowAction::ShowStopAsk]);
        assert_eq!(f.on_tick(t0, QUIET), vec![]); // shown once, never a stop
        // Stop on the card: the recording stops and the card closes.
        assert_eq!(f.on_recording_stopped(), vec![FlowAction::CloseStopAsk]);
        assert_eq!(f.on_tick(t0, QUIET), vec![]);
    }

    #[test]
    fn manual_recording_without_a_call_never_asks() {
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
        // A call that ended before the recording started is not this recording's call.
        assert_eq!(f.on_call(&ended("zoom"), false), vec![]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
    }

    #[test]
    fn manual_recording_never_asks_while_detection_is_off() {
        // With "Detect calls" off the detector reports no start, only the end.
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        assert_eq!(f.on_call(&ended("zoom"), true), vec![]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
    }

    #[test]
    fn call_that_started_before_the_manual_recording_also_asks() {
        // The prompt was open, the user started a recording by hand instead.
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_recording_started_elsewhere();
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![FlowAction::ShowStopAsk]);
    }

    #[test]
    fn keep_going_asks_again_after_five_minutes() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        f.on_call(&started("zoom"), true);
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(t0, QUIET), vec![FlowAction::ShowStopAsk]);
        f.on_stop_ask_keep_going(t0);
        assert_eq!(f.on_tick(t0 + ASK_AGAIN_AFTER - Duration::from_secs(1), QUIET), vec![]);
        assert_eq!(f.on_tick(t0 + ASK_AGAIN_AFTER, TALK), vec![]); // someone talks: wait for a quiet minute
        assert_eq!(f.on_tick(t0 + ASK_AGAIN_AFTER, QUIET), vec![FlowAction::ShowStopAsk]);
    }

    #[test]
    fn closed_card_never_asks_again_for_this_recording() {
        let t0 = Instant::now();
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        f.on_call(&started("zoom"), true);
        f.on_call(&ended("zoom"), true);
        f.on_tick(t0, QUIET);
        f.on_stop_ask_closed();
        assert_eq!(f.on_tick(t0 + ASK_AGAIN_AFTER * 10, QUIET), vec![]);
        // The next recording asks again.
        f.on_recording_stopped();
        f.on_recording_started_elsewhere();
        f.on_call(&started("zoom"), true);
        f.on_call(&ended("zoom"), true);
        assert_eq!(f.on_tick(t0, QUIET), vec![FlowAction::ShowStopAsk]);
    }

    #[test]
    fn call_back_closes_the_open_stop_card() {
        let mut f = DetectionFlow::new();
        f.on_recording_started_elsewhere();
        f.on_call(&started("zoom"), true);
        f.on_call(&ended("zoom"), true);
        f.on_tick(Instant::now(), QUIET);
        assert_eq!(f.on_call(&resumed("zoom"), true), vec![FlowAction::CloseStopAsk]);
        assert_eq!(f.on_tick(Instant::now(), QUIET), vec![]);
    }

    #[test]
    fn cancelled_prompt_does_not_come_back_after_a_mute() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_cancel();
        f.on_call(&ended("zoom"), false);
        assert_eq!(f.on_call(&resumed("zoom"), false), vec![]);
        // A new call of that app (more than 2 min later) asks again.
        f.on_call(&ended("zoom"), false);
        assert_eq!(f.on_call(&started("zoom"), false), vec![show("zoom")]);
    }

    #[test]
    fn cancel_of_one_app_does_not_hide_another_app() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        f.on_cancel();
        assert_eq!(f.on_call(&resumed("teams"), false), vec![show("teams")]);
    }

    #[test]
    fn unanswered_prompt_closed_by_a_mute_shows_again() {
        let mut f = DetectionFlow::new();
        f.on_call(&started("zoom"), false);
        assert_eq!(f.on_call(&ended("zoom"), false), vec![FlowAction::CloseStart]);
        assert_eq!(f.on_call(&resumed("zoom"), false), vec![show("zoom")]);
    }
}
