//! Spike 4 (meeting detection): can a prompt window appear over a full-screen call, and can the user click it there?
//! Run: cargo run --example prompt_window_probe -- [--mode tauri|native|accessory|panel] [--delay 10]
//!   tauri     : Tauri flags only (always_on_top, visible_on_all_workspaces, no focus).
//!   native    : tauri + NSWindow collection behavior (all Spaces, full-screen auxiliary) and the status window level.
//!   accessory : native + the app runs as an accessory (no Dock icon), as menu bar apps do.
//!   panel     : native + the window becomes a non-activating NSPanel (tauri-nspanel); the app keeps its Dock icon.
//! --main-window also opens a normal window at start, as the real app has one on the desktop.
//! --close-after N closes the prompt N s after it opens, as Record/Ignore will do.
//! After the delay the window opens at the top right. Put a call in full screen before that.

use cidre::ns;
use std::time::Duration;
use tauri::{ActivationPolicy, WebviewUrl, WebviewWindowBuilder};
use tauri_nspanel::{tauri_panel, ManagerExt, StyleMask, WebviewWindowExt};

tauri_panel! {
    panel!(PromptPanel {
        config: {
            can_become_key_window: false,
            can_become_main_window: false,
            is_floating_panel: true
        }
    })
}

fn arg(name: &str) -> Option<String> {
    let args: Vec<String> = std::env::args().collect();
    args.iter().position(|a| a == name).and_then(|i| args.get(i + 1).cloned())
}

fn main() {
    let mode = arg("--mode").unwrap_or_else(|| "native".into());
    let main_window = std::env::args().any(|a| a == "--main-window");
    let close_after: Option<u64> = arg("--close-after").and_then(|d| d.parse().ok());
    let delay: u64 = arg("--delay").and_then(|d| d.parse().ok()).unwrap_or(10);
    assert!(["tauri", "native", "accessory", "panel"].contains(&mode.as_str()), "unknown --mode {mode}");
    println!("mode={mode}; the prompt opens in {delay} s. Switch to the full-screen call now.");

    tauri::Builder::default()
        .plugin(tauri_nspanel::init())
        .setup(move |app| {
            if mode == "accessory" {
                app.set_activation_policy(ActivationPolicy::Accessory);
            }
            if main_window {
                WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                    .title("Main window (probe)")
                    .inner_size(600.0, 400.0)
                    .build()?;
            }
            let handle = app.handle().clone();
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_secs(delay));
                let monitor = handle.primary_monitor().ok().flatten();
                let x = monitor.map(|m| m.size().width as f64 / m.scale_factor() - 340.0).unwrap_or(100.0);
                let win = WebviewWindowBuilder::new(&handle, "call-prompt", WebviewUrl::App("index.html".into()))
                    .title("Call detected")
                    .inner_size(320.0, 90.0)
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
                    .expect("build window");
                let native = mode != "tauri";
                let panel = mode == "panel";
                let w = win.clone();
                handle
                    .run_on_main_thread(move || {
                        let ptr = w.ns_window().expect("ns_window");
                        // SAFETY: ns_window() returns the live NSWindow of this webview window; used on the main thread only.
                        let nsw = unsafe { &mut *(ptr as *mut ns::Window) };
                        let prompt_panel = panel.then(|| {
                            let p = w.to_panel::<PromptPanel>().expect("to_panel");
                            p.add_style_mask(StyleMask::empty().nonactivating_panel().into()).expect("nonactivating");
                            p
                        });
                        if native {
                            nsw.set_collection_behavior(
                                ns::WindowCollectionBehavior::CAN_JOIN_ALL_SPACES
                                    | ns::WindowCollectionBehavior::FULL_SCREEN_AUXILIARY
                                    | ns::WindowCollectionBehavior::STATIONARY
                                    | ns::WindowCollectionBehavior::IGNORES_CYCLE,
                            );
                            nsw.set_level(ns::WindowLevel::STATUS);
                        }
                        match &prompt_panel {
                            Some(p) => p.show(),
                            None => w.show().expect("show"),
                        }
                        println!(
                            "[{}] prompt shown: behavior={:#x} level={} style={:#x} on_active_space={}",
                            chrono::Local::now().format("%H:%M:%S"),
                            nsw.collection_behavior().0,
                            nsw.level().0,
                            nsw.style_mask().0,
                            nsw.is_on_active_space()
                        );
                    })
                    .expect("main thread");
                if let Some(secs) = close_after {
                    std::thread::sleep(Duration::from_secs(secs));
                    if panel {
                        // A panel must go back to its window class before close(), or AppKit throws (crate README).
                        let h = handle.clone();
                        handle
                            .run_on_main_thread(move || {
                                let w = h.get_webview_panel("call-prompt").ok().and_then(|p| p.to_window());
                                w.expect("panel to window").close().expect("close prompt");
                            })
                            .expect("main thread");
                    } else {
                        win.close().expect("close prompt");
                    }
                    println!("[{}] prompt closed", chrono::Local::now().format("%H:%M:%S"));
                }
            });
            Ok(())
        })
        .run(tauri::generate_context!("examples/prompt_window_probe/tauri.conf.json"))
        .expect("run probe app");
}
