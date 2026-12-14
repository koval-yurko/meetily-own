//! Spike 1 (meeting detection): log the Core Audio client processes once per second.
//! Prints a timestamped snapshot only when it changes, so state flips (mute, call end) are easy to time.
//! Run: cargo run --example audio_process_probe [-- --all]   (--all also lists idle processes)

use cidre::{core_audio as ca, sys};
use std::collections::HashMap;
use std::time::{Duration, Instant};

extern "C" {
    // Private libSystem API: maps a helper process (WebKit, Chrome helper, avconferenced) to its owner app.
    fn responsibility_get_pid_responsible_for_pid(pid: sys::Pid) -> sys::Pid;
}

fn exe_path(pid: sys::Pid) -> String {
    let mut buf = vec![0u8; libc::PROC_PIDPATHINFO_MAXSIZE as usize];
    let n = unsafe { libc::proc_pidpath(pid, buf.as_mut_ptr().cast(), buf.len() as u32) };
    if n <= 0 {
        return "?".into();
    }
    String::from_utf8_lossy(&buf[..n as usize]).into_owned()
}

fn main() {
    let all = std::env::args().any(|a| a == "--all");
    let me = std::process::id() as sys::Pid;
    let start = Instant::now();
    let mut last = None;
    println!("probe pid={me}; polling every 1 s; Ctrl-C to stop");

    loop {
        let procs = match ca::System::processes() {
            Ok(p) => p,
            Err(e) => {
                eprintln!("processes() failed: {e:?}");
                std::thread::sleep(Duration::from_secs(1));
                continue;
            }
        };

        let rows: Vec<_> = procs
            .iter()
            .filter_map(|p| {
                let pid = p.pid().ok()?;
                let bundle = p.bundle_id().map(|b| b.to_string()).unwrap_or_default();
                let input = p.is_running_input().unwrap_or(false);
                let output = p.is_running_output().unwrap_or(false);
                Some((pid, bundle, input, output))
            })
            .collect();
        let bundles: HashMap<_, _> = rows.iter().map(|(pid, b, ..)| (*pid, b.clone())).collect();

        let mut lines: Vec<String> = rows
            .iter()
            .filter(|(_, _, i, o)| all || *i || *o)
            .map(|(pid, bundle, input, output)| {
                let rpid = unsafe { responsibility_get_pid_responsible_for_pid(*pid) };
                let rbundle = bundles.get(&rpid).filter(|b| !b.is_empty()).cloned().unwrap_or_else(|| exe_path(rpid));
                format!(
                    "  pid={pid:<6} in={} out={} bundle={:<40} resp_pid={rpid:<6} resp={rbundle}{}",
                    *input as u8,
                    *output as u8,
                    if bundle.is_empty() { exe_path(*pid) } else { bundle.clone() },
                    if *pid == me { "  (self)" } else { "" },
                )
            })
            .collect();
        lines.sort();
        let snapshot = lines.join("\n");

        if last.as_ref() != Some(&snapshot) {
            let t = chrono::Local::now().format("%H:%M:%S");
            println!("[{t} +{:.0}s] {} process(es), {} listed", start.elapsed().as_secs_f32(), rows.len(), lines.len());
            println!("{}", if snapshot.is_empty() { "  (none active)" } else { &snapshot });
            last = Some(snapshot);
        }
        std::thread::sleep(Duration::from_secs(1));
    }
}
