//! Meeting detection core: the call state machine and the browser meeting URL matcher.
//! Pure logic, no Core Audio or I/O, so it is unit-tested with a fake clock.
//! Rules and evidence: docs/research/meeting-detection.md (sections 4 and 8).

use std::time::{Duration, Instant};

/// A call starts after the microphone was in use for this long.
pub const START_AFTER: Duration = Duration::from_secs(2);
/// A call ends this long after the app stops using the microphone.
pub const END_AFTER: Duration = Duration::from_secs(8);
/// An app back on the microphone within this time after its call ended is the same call (a mute in Zoom).
pub const NEW_CALL_AFTER: Duration = Duration::from_secs(120);

/// One Core Audio client process at one poll.
#[derive(Debug, Clone)]
pub struct ProcSample {
    pub pid: i32,
    /// Bundle ID of the responsible app (helpers are already mapped to their app).
    pub app_bundle: String,
    pub input: bool,
    pub output: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CallEvent {
    /// `resumed`: the app's call ended less than NEW_CALL_AFTER ago, so this is the same call coming back.
    Started { app_bundle: String, app_name: &'static str, resumed: bool },
    Ended { app_bundle: String },
}

struct AppRule {
    bundle: &'static str,
    name: &'static str,
    /// Browsers and Slack must also play audio, so dictation or a voice message does not start a call.
    needs_output: bool,
    /// Teams releases the microphone on mute: the call continues while a process that had the
    /// microphone still plays audio. Not for browsers: a tab can play a video after the call.
    mic_process_output_keeps_call: bool,
}

const WATCHED: &[AppRule] = &[
    AppRule { bundle: "us.zoom.xos", name: "Zoom", needs_output: false, mic_process_output_keeps_call: false },
    AppRule { bundle: "com.microsoft.teams2", name: "Microsoft Teams", needs_output: false, mic_process_output_keeps_call: true },
    AppRule { bundle: "com.microsoft.teams", name: "Microsoft Teams", needs_output: false, mic_process_output_keeps_call: true },
    AppRule { bundle: "com.tinyspeck.slackmacgap", name: "Slack", needs_output: true, mic_process_output_keeps_call: false },
    AppRule { bundle: "com.google.Chrome", name: "Google Chrome", needs_output: true, mic_process_output_keeps_call: false },
    AppRule { bundle: "com.apple.Safari", name: "Safari", needs_output: true, mic_process_output_keeps_call: false },
];

/// Names a meeting from a browser tab URL. The host must match exactly, so a lookalike host does not.
/// Never log or store the URL itself: a Zoom URL holds the meeting password (`pwd=`).
pub fn meeting_name(raw: &str) -> Option<&'static str> {
    let url = url::Url::parse(raw).ok()?;
    if url.scheme() != "https" {
        return None;
    }
    let host = url.host_str()?;
    let mut seg = url.path().trim_start_matches('/').split('/');
    let is_id = |s: Option<&str>| s.is_some_and(|s| !s.is_empty() && s.chars().all(|c| c.is_ascii_digit()));
    match host {
        // A meeting code looks like abc-defg-hij; the Meet home page has none.
        "meet.google.com" => seg
            .next()
            .is_some_and(|code| {
                let parts: Vec<_> = code.split('-').collect();
                parts.len() == 3 && parts.iter().all(|p| !p.is_empty() && p.chars().all(|c| c.is_ascii_lowercase()))
            })
            .then_some("Google Meet"),
        // Teams on the web has one URL for calls and chat; the microphone flag decides if there is a call.
        "teams.microsoft.com" | "teams.live.com" | "teams.cloud.microsoft" => Some("Microsoft Teams"),
        // Meeting pages: /j/<id>, /wc/<id>/..., /wc/start/..., /wc/join/...; not /wc/home.
        h if h == "zoom.us" || h.ends_with(".zoom.us") => match seg.next() {
            Some("j") => is_id(seg.next()),
            Some("wc") => {
                let next = seg.next();
                matches!(next, Some("start" | "join")) || is_id(next)
            }
            _ => false,
        }
        .then_some("Zoom"),
        _ => None,
    }
}

/// Names a detected call: the meeting tab name for a browser, else "<app> call" (Teams, Zoom, Slack share one name per app).
pub fn call_name(app_bundle: &str, browser_meeting: Option<&str>) -> String {
    if let Some(m) = browser_meeting {
        return m.to_string();
    }
    match WATCHED.iter().find(|r| r.bundle == app_bundle).map(|r| r.name) {
        Some("Microsoft Teams") => "Teams call".into(),
        Some(n) => format!("{n} call"),
        None => "Call".into(),
    }
}

enum CallState {
    /// The microphone is in use since this time, but not long enough for a call.
    Pending { since: Instant },
    /// `mic_pids` had the microphone during this call.
    Active { last_alive: Instant, mic_pids: Vec<i32> },
}

/// Turns 1 s samples of the Core Audio process list into call start and end events, one call per app.
pub struct CallDetector {
    own_pid: i32,
    calls: std::collections::HashMap<&'static str, CallState>,
    /// When each app's last call ended.
    ended_at: std::collections::HashMap<&'static str, Instant>,
}

impl CallDetector {
    pub fn new(own_pid: i32) -> Self {
        Self { own_pid, calls: Default::default(), ended_at: Default::default() }
    }

    pub fn tick(&mut self, now: Instant, samples: &[ProcSample]) -> Vec<CallEvent> {
        let mut events = Vec::new();
        for rule in WATCHED {
            // Our recorder also uses the microphone; never count it.
            let procs: Vec<_> =
                samples.iter().filter(|s| s.app_bundle == rule.bundle && s.pid != self.own_pid).collect();
            let input = procs.iter().any(|s| s.input);
            let output = procs.iter().any(|s| s.output);

            match self.calls.get_mut(rule.bundle) {
                Some(CallState::Active { last_alive, mic_pids }) => {
                    for s in procs.iter().filter(|s| s.input) {
                        if !mic_pids.contains(&s.pid) {
                            mic_pids.push(s.pid);
                        }
                    }
                    let mic_output =
                        rule.mic_process_output_keeps_call && procs.iter().any(|s| s.output && mic_pids.contains(&s.pid));
                    if input || mic_output {
                        *last_alive = now;
                    } else if now.duration_since(*last_alive) >= END_AFTER {
                        self.calls.remove(rule.bundle);
                        self.ended_at.insert(rule.bundle, now);
                        events.push(CallEvent::Ended { app_bundle: rule.bundle.into() });
                    }
                }
                Some(CallState::Pending { since }) => {
                    if !input || (rule.needs_output && !output) {
                        self.calls.remove(rule.bundle);
                    } else if now.duration_since(*since) >= START_AFTER {
                        let mic_pids = procs.iter().filter(|s| s.input).map(|s| s.pid).collect();
                        self.calls.insert(rule.bundle, CallState::Active { last_alive: now, mic_pids });
                        let resumed = self
                            .ended_at
                            .remove(rule.bundle)
                            .is_some_and(|at| now.duration_since(at) < NEW_CALL_AFTER);
                        events.push(CallEvent::Started { app_bundle: rule.bundle.into(), app_name: rule.name, resumed });
                    }
                }
                None => {
                    if input && (!rule.needs_output || output) {
                        self.calls.insert(rule.bundle, CallState::Pending { since: now });
                    }
                }
            }
        }
        events
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ZOOM: &str = "us.zoom.xos";
    const TEAMS: &str = "com.microsoft.teams2";
    const CHROME: &str = "com.google.Chrome";
    const OWN_PID: i32 = 1;

    fn p(pid: i32, app: &str, input: bool, output: bool) -> ProcSample {
        ProcSample { pid, app_bundle: app.into(), input, output }
    }

    /// Feeds the same samples once per second from `from` to `to` seconds (inclusive) and collects the events.
    fn run(d: &mut CallDetector, t0: Instant, from: u64, to: u64, samples: &[ProcSample]) -> Vec<(u64, CallEvent)> {
        (from..=to)
            .flat_map(|s| d.tick(t0 + Duration::from_secs(s), samples).into_iter().map(move |e| (s, e)))
            .collect()
    }

    fn started(app: &str, name: &'static str) -> CallEvent {
        CallEvent::Started { app_bundle: app.into(), app_name: name, resumed: false }
    }

    fn ended(app: &str) -> CallEvent {
        CallEvent::Ended { app_bundle: app.into() }
    }

    #[test]
    fn call_names() {
        assert_eq!(call_name("us.zoom.xos", None), "Zoom call");
        assert_eq!(call_name("com.microsoft.teams2", None), "Teams call");
        assert_eq!(call_name("com.microsoft.teams", None), "Teams call");
        assert_eq!(call_name("com.tinyspeck.slackmacgap", None), "Slack call");
        assert_eq!(call_name("com.google.Chrome", Some("Google Meet")), "Google Meet");
        assert_eq!(call_name("com.google.Chrome", None), "Google Chrome call");
        assert_eq!(call_name("com.apple.Safari", None), "Safari call");
    }

    #[test]
    fn call_starts_after_two_seconds_of_input() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let zoom = [p(10, ZOOM, true, true)];
        assert_eq!(run(&mut d, t0, 0, 1, &zoom), vec![]);
        assert_eq!(run(&mut d, t0, 2, 5, &zoom), vec![(2, started(ZOOM, "Zoom"))]);
    }

    #[test]
    fn short_input_does_not_start_a_call() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        assert_eq!(run(&mut d, t0, 0, 1, &[p(10, ZOOM, true, true)]), vec![]);
        assert_eq!(run(&mut d, t0, 2, 3, &[]), vec![]);
        // The 2 s timer restarts after the gap.
        assert_eq!(run(&mut d, t0, 4, 5, &[p(10, ZOOM, true, true)]), vec![]);
        assert_eq!(run(&mut d, t0, 6, 6, &[p(10, ZOOM, true, true)]), vec![(6, started(ZOOM, "Zoom"))]);
    }

    #[test]
    fn call_ends_eight_seconds_after_input_stops() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        run(&mut d, t0, 0, 10, &[p(10, ZOOM, true, true)]);
        // Last input at 10 s; the end is reported at 18 s, not before.
        assert_eq!(run(&mut d, t0, 11, 17, &[]), vec![]);
        assert_eq!(run(&mut d, t0, 18, 20, &[]), vec![(18, ended(ZOOM))]);
    }

    #[test]
    fn mic_back_within_two_minutes_is_the_same_call() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let zoom = [p(10, ZOOM, true, true)];
        run(&mut d, t0, 0, 10, &zoom);
        // A 60 s mute: Zoom releases the microphone, the call ends at 18 s, then the user unmutes at 70 s.
        assert_eq!(run(&mut d, t0, 11, 69, &[]), vec![(18, ended(ZOOM))]);
        let resumed = CallEvent::Started { app_bundle: ZOOM.into(), app_name: "Zoom", resumed: true };
        assert_eq!(run(&mut d, t0, 70, 72, &zoom), vec![(72, resumed)]);
    }

    #[test]
    fn mic_back_after_two_minutes_is_a_new_call() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let zoom = [p(10, ZOOM, true, true)];
        run(&mut d, t0, 0, 10, &zoom);
        assert_eq!(run(&mut d, t0, 11, 137, &[]), vec![(18, ended(ZOOM))]);
        // Ended at 18 s; the new call starts at 138 + 2 = 140 s, 122 s later.
        assert_eq!(run(&mut d, t0, 138, 140, &zoom), vec![(140, started(ZOOM, "Zoom"))]);
        // And only once: the next end and start count from this call.
        assert_eq!(run(&mut d, t0, 141, 200, &zoom), vec![]);
    }

    #[test]
    fn gap_shorter_than_end_delay_keeps_the_call() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        run(&mut d, t0, 0, 10, &[p(10, ZOOM, true, true)]);
        assert_eq!(run(&mut d, t0, 11, 17, &[]), vec![]);
        assert_eq!(run(&mut d, t0, 18, 30, &[p(10, ZOOM, true, true)]), vec![]);
    }

    #[test]
    fn unwatched_apps_and_own_pid_are_ignored() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let noise = [
            p(OWN_PID, ZOOM, true, true), // our recorder, even with a watched bundle
            p(20, "com.apple.FaceTime", true, true),
            p(21, "systemsoundserverd", false, true),
        ];
        assert_eq!(run(&mut d, t0, 0, 30, &noise), vec![]);
    }

    #[test]
    fn browser_needs_output_to_start() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        // Dictation or a voice recorder in a tab: microphone only.
        assert_eq!(run(&mut d, t0, 0, 10, &[p(30, CHROME, true, false)]), vec![]);
        assert_eq!(
            run(&mut d, t0, 11, 13, &[p(30, CHROME, true, true)]),
            vec![(13, started(CHROME, "Google Chrome"))]
        );
    }

    #[test]
    fn browser_call_ends_on_input_even_if_audio_keeps_playing() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        run(&mut d, t0, 0, 10, &[p(30, CHROME, true, true)]);
        // A video plays in another tab after the call.
        assert_eq!(run(&mut d, t0, 11, 20, &[p(30, CHROME, false, true)]), vec![(18, ended(CHROME))]);
    }

    #[test]
    fn teams_mute_keeps_the_call_while_the_mic_process_plays_audio() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let host = 70;
        let helper = 71;
        assert_eq!(
            run(&mut d, t0, 0, 10, &[p(host, TEAMS, true, true)]),
            vec![(2, started(TEAMS, "Microsoft Teams"))]
        );
        // Mute for 60 s: the microphone process drops input but keeps output.
        assert_eq!(run(&mut d, t0, 11, 70, &[p(host, TEAMS, false, true)]), vec![]);
        // Leave: the microphone process stops; the other helper still plays a sound.
        assert_eq!(run(&mut d, t0, 71, 90, &[p(helper, TEAMS, false, true)]), vec![(78, ended(TEAMS))]);
    }

    #[test]
    fn teams_helper_output_alone_does_not_start_a_call() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        assert_eq!(run(&mut d, t0, 0, 30, &[p(71, TEAMS, false, true)]), vec![]);
    }

    #[test]
    fn processes_of_one_app_are_merged() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let two = [p(70, TEAMS, true, true), p(71, TEAMS, false, true)];
        assert_eq!(run(&mut d, t0, 0, 10, &two), vec![(2, started(TEAMS, "Microsoft Teams"))]);
    }

    #[test]
    fn two_apps_have_separate_calls() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let both = [p(10, ZOOM, true, true), p(30, CHROME, true, true)];
        let mut ev = run(&mut d, t0, 0, 5, &both);
        ev.sort_by_key(|(s, e)| (*s, format!("{e:?}")));
        assert_eq!(ev, vec![(2, started(CHROME, "Google Chrome")), (2, started(ZOOM, "Zoom"))]);
        assert_eq!(run(&mut d, t0, 6, 20, &[p(30, CHROME, true, true)]), vec![(13, ended(ZOOM))]);
    }

    #[test]
    fn classic_teams_and_slack_are_watched() {
        let (mut d, t0) = (CallDetector::new(OWN_PID), Instant::now());
        let s = [p(40, "com.microsoft.teams", true, true), p(41, "com.tinyspeck.slackmacgap", true, true)];
        let mut ev = run(&mut d, t0, 0, 2, &s);
        ev.sort_by_key(|(s, e)| (*s, format!("{e:?}")));
        assert_eq!(
            ev,
            vec![(2, started("com.microsoft.teams", "Microsoft Teams")), (2, started("com.tinyspeck.slackmacgap", "Slack"))]
        );
    }

    #[test]
    fn meeting_urls() {
        let cases = [
            ("https://meet.google.com/abc-defg-hij", Some("Google Meet")),
            ("https://meet.google.com/abc-defg-hij?authuser=0&pli=1", Some("Google Meet")),
            ("https://meet.google.com/", None),
            ("https://meet.google.com/landing", None),
            ("https://notmeet.google.com.evil.example/abc-defg-hij", None),
            ("https://meet.google.com.evil.example/abc-defg-hij", None),
            ("http://meet.google.com/abc-defg-hij", None),
            ("https://teams.microsoft.com/v2/", Some("Microsoft Teams")),
            ("https://teams.live.com/v2/", Some("Microsoft Teams")),
            ("https://teams.cloud.microsoft/", Some("Microsoft Teams")),
            ("https://teams.microsoft.com.evil.example/", None),
            ("https://us02web.zoom.us/j/123456789", Some("Zoom")),
            ("https://app.zoom.us/wc/12345678901/start?fromPWA=1&pwd=x", Some("Zoom")),
            ("https://app.zoom.us/wc/start/webmeeting?fromPWA=1", Some("Zoom")),
            ("https://app.zoom.us/wc/join/12345678901", Some("Zoom")),
            ("https://app.zoom.us/wc/home?from=pwa", None),
            ("https://zoom.us/j/abc", None),
            ("https://zoom.us/pricing", None),
            ("https://zoom.us.evil.com/j/123", None),
            ("https://evilzoom.us/j/123", None),
            ("not a url", None),
        ];
        for (url, want) in cases {
            assert_eq!(meeting_name(url), want, "{url}");
        }
    }
}
