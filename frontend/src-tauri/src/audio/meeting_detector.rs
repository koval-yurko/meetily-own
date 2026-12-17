//! Meeting detection poller: reads the Core Audio client processes once per second,
//! feeds `CallDetector` and reports call starts and ends. Runs on its own thread.

use std::collections::HashMap;
use std::io::Read;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use cidre::{core_audio as ca, sys};
use log::{info, warn};
use tauri::{AppHandle, Runtime};

use super::meeting_detection::{call_name, meeting_name, CallDetector, CallEvent, ProcSample};

extern "C" {
    // Private libSystem API: maps a helper process (WebKit, Chrome helper, avconferenced) to its owner app.
    fn responsibility_get_pid_responsible_for_pid(pid: sys::Pid) -> sys::Pid;
}

const OSASCRIPT_TIMEOUT: Duration = Duration::from_secs(3);
/// The reader always gets this long after a successful exit, so an exit just before the deadline keeps its output.
const READER_GRACE: Duration = Duration::from_millis(100);

/// Meeting name of the tabs in the osascript output. The browser has one microphone flag for all tabs,
/// so with different meetings open we cannot tell which one is the call: None. Never log the URL.
pub fn first_meeting_name(osascript_stdout: &str) -> Option<&'static str> {
    let mut names = osascript_stdout.lines().filter_map(meeting_name);
    let first = names.next()?;
    names.all(|n| n == first).then_some(first)
}

/// Bundle id of the app that owns a process: the responsible process's, else the process's own.
fn owner_bundle(own_bundle: &str, responsible_bundle: Option<&str>) -> String {
    responsible_bundle.filter(|b| !b.is_empty()).unwrap_or(own_bundle).to_string()
}

// Guarded by `is running`, so the script never launches a browser that is closed.
fn script(bundle: &str) -> String {
    format!(
        r#"if application id "{bundle}" is running then
  set out to ""
  tell application id "{bundle}"
    repeat with w in windows
      repeat with t in tabs of w
        set out to out & (URL of t) & linefeed
      end repeat
    end repeat
  end tell
  return out
end if
return "NOT_RUNNING""#
    )
}

fn reader_wait(deadline: Instant, now: Instant) -> Duration {
    deadline.saturating_duration_since(now).max(READER_GRACE)
}

/// Stdout of the command when it exits with success; None on a spawn error, a failure or the timeout.
/// The child stays on this thread, so a kill never hits a reaped child whose pid was reused.
fn run_with_timeout(cmd: &mut Command, timeout: Duration) -> Option<String> {
    let mut child = cmd.stdout(Stdio::piped()).spawn().ok()?;
    let mut stdout = child.stdout.take()?;
    // Read on a helper thread so a full pipe cannot stall the child.
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut out = String::new();
        let _ = stdout.read_to_string(&mut out);
        let _ = tx.send(out);
    });
    let deadline = Instant::now() + timeout;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => {
                return status.success().then(|| rx.recv_timeout(reader_wait(deadline, Instant::now())).ok()).flatten();
            }
            Ok(None) if Instant::now() < deadline => std::thread::sleep(Duration::from_millis(20)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return None;
            }
        }
    }
}

/// Meeting name of an open tab in the browser, or None on any error (also a timeout or a refused Automation permission).
fn browser_meeting_name(bundle: &str) -> Option<&'static str> {
    let mut cmd = Command::new("/usr/bin/osascript");
    cmd.args(["-e", &script(bundle)]).stderr(Stdio::null());
    let out = run_with_timeout(&mut cmd, OSASCRIPT_TIMEOUT);
    if out.is_none() {
        warn!("Meeting detection: browser tab lookup for {bundle} failed or timed out");
    }
    first_meeting_name(&out?)
}

/// Core Audio client processes that use input or output, each with the bundle id of its responsible app.
fn read_samples() -> Vec<ProcSample> {
    let Ok(procs) = ca::System::processes() else { return Vec::new() };
    let rows: Vec<_> = procs
        .iter()
        .filter_map(|p| {
            let pid = p.pid().ok()?;
            let bundle = p.bundle_id().map(|b| b.to_string()).unwrap_or_default();
            Some((pid, bundle, p.is_running_input().unwrap_or(false), p.is_running_output().unwrap_or(false)))
        })
        .collect();
    let bundles: HashMap<_, _> = rows.iter().map(|(pid, b, ..)| (*pid, b.clone())).collect();
    rows.iter()
        .filter(|(_, _, i, o)| *i || *o)
        .map(|(pid, own_bundle, input, output)| {
            let rpid = unsafe { responsibility_get_pid_responsible_for_pid(*pid) };
            let app_bundle = owner_bundle(own_bundle, bundles.get(&rpid).map(String::as_str));
            ProcSample { pid: *pid, app_bundle, input: *input, output: *output }
        })
        .collect()
}

/// Spawns the poller thread. It always ticks the detector; while detection is disabled or onboarding is
/// incomplete it drops `Started` but still delivers `Ended`, so a detected recording stops at its call end.
pub fn spawn_meeting_detector<R: Runtime>(
    app: AppHandle<R>,
    on_event: impl Fn(&AppHandle<R>, CallEvent, String) + Send + 'static,
    on_tick: impl Fn(&AppHandle<R>) + Send + 'static,
) {
    std::thread::spawn(move || {
        let own_pid = std::process::id() as i32;
        let mut detector = CallDetector::new(own_pid);
        let mut warned = false;
        loop {
            std::thread::sleep(Duration::from_secs(1));
            let events = detector.tick(Instant::now(), &read_samples());
            on_tick(&app);
            if events.is_empty() {
                continue;
            }
            let enabled = tauri::async_runtime::block_on(async {
                let prefs = super::recording_preferences::load_recording_preferences(&app).await?;
                let onboarding = crate::onboarding::load_onboarding_status(&app).await?;
                anyhow::Ok(prefs.meeting_detection_enabled && onboarding.completed)
            })
            .unwrap_or_else(|e| {
                if !std::mem::replace(&mut warned, true) {
                    warn!("Meeting detection: cannot read preferences, treating as disabled: {e}");
                }
                false
            });
            for event in events {
                match &event {
                    CallEvent::Started { app_bundle, .. } if !enabled => {
                        info!("Meeting detection off: ignored call start in {app_bundle}");
                    }
                    CallEvent::Started { app_bundle, .. } => {
                        let browser = matches!(app_bundle.as_str(), "com.google.Chrome" | "com.apple.Safari")
                            .then(|| browser_meeting_name(app_bundle))
                            .flatten();
                        let name = call_name(app_bundle, browser);
                        info!("Call started: {app_bundle} ({name})");
                        on_event(&app, event, name);
                    }
                    CallEvent::Ended { app_bundle } => {
                        info!("Call ended: {app_bundle}");
                        on_event(&app, event.clone(), String::new());
                    }
                }
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_meeting_name_picks_a_meeting_tab() {
        assert_eq!(
            first_meeting_name("https://example.com\nhttps://meet.google.com/abc-defg-hij\n"),
            Some("Google Meet")
        );
    }

    #[test]
    fn several_different_meeting_tabs_give_no_name() {
        assert_eq!(first_meeting_name("https://meet.google.com/abc-defg-hij\nhttps://teams.live.com/v2/\n"), None);
    }

    #[test]
    fn same_meeting_twice_keeps_the_name() {
        assert_eq!(
            first_meeting_name("https://meet.google.com/abc-defg-hij\nhttps://meet.google.com/xyz-abcd-efg\n"),
            Some("Google Meet")
        );
    }

    #[test]
    fn owner_falls_back_to_own_bundle() {
        assert_eq!(owner_bundle("com.apple.WebKit.GPU", None), "com.apple.WebKit.GPU");
        assert_eq!(owner_bundle("x", Some("com.apple.Safari")), "com.apple.Safari");
        assert_eq!(owner_bundle("x", Some("")), "x");
    }

    #[test]
    fn browser_name_falls_back_on_error() {
        assert_eq!(first_meeting_name("NOT_RUNNING"), None);
        assert_eq!(first_meeting_name(""), None);
    }

    #[test]
    fn run_with_timeout_returns_stdout_of_a_successful_command() {
        assert_eq!(run_with_timeout(Command::new("/bin/echo").arg("hi"), Duration::from_secs(3)).as_deref(), Some("hi\n"));
    }

    #[test]
    fn run_with_timeout_kills_a_slow_command() {
        for _ in 0..2 {
            let started = Instant::now();
            assert_eq!(run_with_timeout(Command::new("/bin/sleep").arg("5"), Duration::from_millis(200)), None);
            assert!(started.elapsed() < Duration::from_millis(900), "took {:?}", started.elapsed());
        }
    }

    #[test]
    fn reader_gets_a_grace_after_an_exit_near_the_deadline() {
        let now = Instant::now();
        assert_eq!(reader_wait(now, now), Duration::from_millis(100));
        assert_eq!(reader_wait(now + Duration::from_millis(30), now), Duration::from_millis(100));
        assert_eq!(reader_wait(now + Duration::from_secs(2), now), Duration::from_secs(2));
    }

    #[test]
    fn run_with_timeout_gives_none_on_failure() {
        assert_eq!(run_with_timeout(&mut Command::new("/usr/bin/false"), Duration::from_secs(3)), None);
        assert_eq!(run_with_timeout(&mut Command::new("/nonexistent/binary"), Duration::from_secs(3)), None);
    }
}
