// audio/transcription/mod.rs
//
// Live transcription: the bridge to the Python sidecar (WS /transcribe), which streams the VAD
// speech to the external STT service. No model runs in the app.

pub mod bridge;

pub use bridge::{reset_speech_detected_flag, start_transcription_task, TranscriptUpdate};
