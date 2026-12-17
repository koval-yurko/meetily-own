//! When the VAD last heard speech in the mixed recording (microphone and system together).
//! Meeting detection reads it: a call ends only after a quiet minute (docs/research/yogurt-comparison.md §5).

use std::sync::Mutex;
use std::time::{Duration, Instant};

static LAST_SPEECH: Mutex<Option<Instant>> = Mutex::new(None);

/// A new recording: its silence counts from its start.
pub fn reset() {
    mark();
}

/// The VAD is in speech or finished a speech segment.
pub fn mark() {
    *LAST_SPEECH.lock().unwrap_or_else(|e| e.into_inner()) = Some(Instant::now());
}

/// How long no speech was heard; None before the first recording.
/// shortcut: a stalled pipeline also reads as silence, so a dead capture can still auto-stop; add a
/// "last audio frame" time and treat a gap as no evidence if a stall stops a live call.
pub fn silent_for(now: Instant) -> Option<Duration> {
    LAST_SPEECH.lock().unwrap_or_else(|e| e.into_inner()).map(|t| now.saturating_duration_since(t))
}
