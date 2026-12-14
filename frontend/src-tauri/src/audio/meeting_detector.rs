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

/// First tab URL in the osascript output that is a meeting. Never log the URL.
pub fn first_meeting_name(osascript_stdout: &str) -> Option<&'static str> {
    osascript_stdout.lines().find_map(meeting_name)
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

/// Meeting name of an open tab in the browser, or None on any error (also a timeout or a refused Automation permission).
fn browser_meeting_name(bundle: &str) -> Option<&'static str> {
    let mut child = Command::new("/usr/bin/osascript")
        .args(["-e", &script(bundle)])
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .ok()?;
    let mut stdout = child.stdout.take()?;
    let pid = child.id();
    // Read on a helper thread so a full pipe cannot stall the child; kill the child at the deadline.
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut out = String::new();
        let _ = stdout.read_to_string(&mut out);
        let ok = child.wait().map(|s| s.success()).unwrap_or(false);
        let _ = tx.send(ok.then_some(out));
    });
    match rx.recv_timeout(OSASCRIPT_TIMEOUT) {
        Ok(Some(out)) => first_meeting_name(&out),
        Ok(None) => None,
        Err(_) => {
            unsafe { libc::kill(pid as i32, libc::SIGKILL) };
            warn!("Meeting detection: browser tab lookup for {bundle} timed out");
            None
        }
    }
}

fn exe_path(pid: sys::Pid) -> String {
    let mut buf = vec![0u8; libc::PROC_PIDPATHINFO_MAXSIZE as usize];
    let n = unsafe { libc::proc_pidpath(pid, buf.as_mut_ptr().cast(), buf.len() as u32) };
    if n <= 0 { String::new() } else { String::from_utf8_lossy(&buf[..n as usize]).into_owned() }
}

/// Core Audio client processes that use input or output, each with the bundle id of its responsible app.
fn read_samples(own_pid: i32) -> Vec<ProcSample> {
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
            let app_bundle = if *pid == own_pid {
                own_bundle.clone()
            } else {
                bundles.get(&rpid).filter(|b| !b.is_empty()).cloned().unwrap_or_else(|| exe_path(rpid))
            };
            ProcSample { pid: *pid, app_bundle, input: *input, output: *output }
        })
        .collect()
}

/// Spawns the poller thread. It always ticks the detector; while detection is disabled or onboarding is
/// incomplete it drops `Started` but still delivers `Ended`, so a detected recording stops at its call end.
pub fn spawn_meeting_detector<R: Runtime>(
    app: AppHandle<R>,
    on_event: impl Fn(&AppHandle<R>, CallEvent, String) + Send + 'static,
) {
    std::thread::spawn(move || {
        let own_pid = std::process::id() as i32;
        let mut detector = CallDetector::new(own_pid);
        let mut warned = false;
        loop {
            std::thread::sleep(Duration::from_secs(1));
            let events = detector.tick(Instant::now(), &read_samples(own_pid));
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
    fn browser_name_falls_back_on_error() {
        assert_eq!(first_meeting_name("NOT_RUNNING"), None);
        assert_eq!(first_meeting_name(""), None);
    }
}
