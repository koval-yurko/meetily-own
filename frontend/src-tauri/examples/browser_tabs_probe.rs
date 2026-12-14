//! Spike 3 (meeting detection): read the tab URLs of Chrome and Safari with osascript and name the meeting.
//! Run: cargo run --example browser_tabs_probe [-- --watch]   (--watch repeats every 2 s)
//! The URL matcher is `app_lib::audio::meeting_detection::meeting_name` (unit-tested there).
//! From Terminal, macOS asks the Automation permission for Terminal, not for Meetily. The signed app needs its own test.

use std::process::Command;
use std::time::{Duration, Instant};
use app_lib::audio::meeting_detection::meeting_name;
use url::Url;

const BROWSERS: [(&str, &str); 2] = [("com.google.Chrome", "Google Chrome"), ("com.apple.Safari", "Safari")];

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

fn probe_once() {
    for (bundle, name) in BROWSERS {
        let start = Instant::now();
        let out = Command::new("/usr/bin/osascript").args(["-e", &script(bundle)]).output();
        let ms = start.elapsed().as_millis();
        match out {
            Err(e) => println!("{name}: failed to run osascript: {e}"),
            Ok(o) if !o.status.success() => {
                // -1743 = the user refused Automation; -600 = the app quit while the script ran.
                println!("{name}: error after {ms} ms: {}", String::from_utf8_lossy(&o.stderr).trim());
            }
            Ok(o) => {
                let text = String::from_utf8_lossy(&o.stdout);
                if text.trim() == "NOT_RUNNING" {
                    println!("{name}: not running ({ms} ms)");
                    continue;
                }
                let urls: Vec<_> = text.lines().filter(|l| !l.is_empty()).collect();
                let hits: Vec<_> = urls.iter().filter_map(|u| meeting_name(u).map(|m| (m, *u))).collect();
                println!("{name}: {} tab(s) in {ms} ms, {} meeting tab(s)", urls.len(), hits.len());
                // Print only the name and host: paths and queries hold meeting IDs and passwords (Zoom `pwd=`).
                for (m, u) in hits {
                    let host = Url::parse(u).ok().and_then(|u| u.host_str().map(str::to_owned)).unwrap_or_default();
                    println!("  {m} ({host})");
                }
            }
        }
    }
}

fn main() {
    let args: Vec<_> = std::env::args().collect();
    let watch = args.iter().any(|a| a == "--watch");
    loop {
        println!("[{}]", chrono::Local::now().format("%H:%M:%S"));
        probe_once();
        if !watch {
            break;
        }
        std::thread::sleep(Duration::from_secs(2));
    }
}
