// audio/transcription/bridge.rs
//
// Live transcription bridge (Phase 4): each VAD speech chunk goes to the Python sidecar over
// WS /transcribe (docs/architecture/model-interfaces.md section 1); each final segment comes
// back as the same `transcript-update` Tauri event as before, so the recording screen does not
// change. A failure of the sidecar or of the STT service never stops the recording: the bridge
// emits `transcription-unavailable` and keeps draining the channel.

use crate::audio::AudioChunk;
use futures_util::{SinkExt, StreamExt};
use log::{info, warn};
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager, Runtime};
use tokio::sync::mpsc::UnboundedReceiver;
use tokio_tungstenite::tungstenite::client::IntoClientRequest;
use tokio_tungstenite::tungstenite::Message;

/// Sequence counter for transcript updates (unique within the app run, as before).
static SEQUENCE_COUNTER: AtomicU64 = AtomicU64::new(0);
/// `speech-detected` is emitted once per recording.
static SPEECH_DETECTED_EMITTED: AtomicBool = AtomicBool::new(false);

/// How long the bridge waits for the sidecar URL when a recording starts.
const BACKEND_WAIT: Duration = Duration::from_secs(10);
/// After `end`, the sidecar sends the last finals and `closed`. Its own limit for the STT close is
/// 10 s (model-interfaces section 6); this one also covers a reconnect at the stop.
const CLOSE_WAIT: Duration = Duration::from_secs(30);

pub fn reset_speech_detected_flag() {
    SPEECH_DETECTED_EMITTED.store(false, Ordering::SeqCst);
}

#[derive(Debug, Serialize, Deserialize, Clone)]
pub struct TranscriptUpdate {
    pub text: String,
    pub timestamp: String, // Wall-clock time for reference (e.g., "14:30:05")
    pub source: String,
    pub sequence_id: u64,
    pub chunk_start_time: f64, // Legacy field, kept for compatibility
    pub is_partial: bool,
    pub confidence: f32,
    pub audio_start_time: f64, // Seconds from recording start (e.g., 125.3)
    pub audio_end_time: f64,   // Seconds from recording start (e.g., 128.6)
    pub duration: f64,         // Segment duration in seconds (e.g., 3.3)
    pub speaker: Option<String>,      // "Speaker N" from the live speaker route, or None
    pub speaker_name: Option<String>, // the speaker library name of that voice, or None
}

/// A message from the sidecar (model-interfaces section 1).
#[derive(Debug, Deserialize, PartialEq)]
#[serde(tag = "type", rename_all = "lowercase")]
enum SidecarMessage {
    Segment {
        text: String,
        is_partial: bool,
        confidence: Option<f32>,
        audio_start_time: f64,
        audio_end_time: f64,
        #[serde(default)]
        speaker: Option<String>,
        #[serde(default)]
        speaker_name: Option<String>,
    },
    Error {
        kind: String,
        message: String,
    },
    Closed {
        segments: u64,
    },
}

/// The event for a final segment. Partials are not forwarded: the recording screen keeps 1 entry
/// per sequence_id and ignores later updates of it, so only the final text may reach it.
fn final_update(
    text: &str,
    confidence: Option<f32>,
    start: f64,
    end: f64,
    speaker: Option<String>,
    speaker_name: Option<String>,
) -> TranscriptUpdate {
    TranscriptUpdate {
        text: text.trim().to_string(),
        timestamp: format_current_timestamp(),
        source: "Audio".to_string(),
        sequence_id: SEQUENCE_COUNTER.fetch_add(1, Ordering::SeqCst),
        chunk_start_time: start,
        is_partial: false,
        confidence: confidence.unwrap_or(0.85),
        audio_start_time: start,
        audio_end_time: end,
        duration: (end - start).max(0.0),
        speaker,
        speaker_name,
    }
}

/// The 2 frames of a speech chunk: the JSON header and the f32 LE samples (16 kHz mono).
/// Each VAD chunk is 1 whole speech segment, so `speech_end` is always true (Finalize).
fn chunk_frames(seq: u64, chunk: &AudioChunk) -> (String, Vec<u8>) {
    let samples = if chunk.sample_rate != 16000 {
        crate::audio::audio_processing::resample_audio(&chunk.data, chunk.sample_rate, 16000)
    } else {
        chunk.data.clone()
    };
    let end = chunk.timestamp + samples.len() as f64 / 16000.0;
    let header = serde_json::json!({
        "type": "chunk", "seq": seq, "audio_start_time": chunk.timestamp, "audio_end_time": end, "speech_end": true,
    });
    let bytes = samples.iter().flat_map(|s| s.to_le_bytes()).collect();
    (header.to_string(), bytes)
}

fn ws_url(http_url: &str) -> String {
    let base = http_url.trim_end_matches('/');
    let base = base
        .strip_prefix("https://")
        .map(|rest| format!("wss://{}", rest))
        .or_else(|| base.strip_prefix("http://").map(|rest| format!("ws://{}", rest)))
        .unwrap_or_else(|| base.to_string());
    format!("{}/transcribe", base)
}

struct Unavailable<R: Runtime> {
    app: AppHandle<R>,
    reported: bool,
}

impl<R: Runtime> Unavailable<R> {
    /// "Transcription unavailable": shown once per recording; the recording continues.
    fn report(&mut self, kind: &str, message: &str) {
        warn!("Live transcription unavailable: {}", kind);
        if !self.reported {
            self.reported = true;
            let _ = self.app.emit(
                "transcription-unavailable",
                serde_json::json!({ "kind": kind, "message": message }),
            );
        }
    }
}

async fn drain(receiver: &mut UnboundedReceiver<AudioChunk>) {
    // The pipeline still sends speech until stop; the recording file gets the mixed audio anyway.
    while receiver.recv().await.is_some() {}
}

pub fn start_transcription_task<R: Runtime>(
    app: AppHandle<R>,
    mut receiver: UnboundedReceiver<AudioChunk>,
) -> tokio::task::JoinHandle<()> {
    tokio::spawn(async move {
        let mut unavailable = Unavailable { app: app.clone(), reported: false };
        let backend = match app.try_state::<crate::backend_sidecar::BackendSidecarState>() {
            Some(sidecar) => sidecar.url(BACKEND_WAIT).await,
            None => Err("The backend is not set up.".to_string()),
        };
        let backend = match backend {
            Ok(b) => b,
            Err(_) => {
                unavailable.report("transient", "The app backend is not running.");
                return drain(&mut receiver).await;
            }
        };
        let mut request = match ws_url(&backend.url).into_client_request() {
            Ok(r) => r,
            Err(_) => {
                unavailable.report("bad_request", "The backend URL is not valid.");
                return drain(&mut receiver).await;
            }
        };
        if let Ok(value) = format!("Bearer {}", backend.token).parse() {
            request.headers_mut().insert("Authorization", value);
        }
        let socket = match tokio_tungstenite::connect_async(request).await {
            Ok((socket, _)) => socket,
            Err(e) => {
                warn!("Could not connect to the backend /transcribe: {}", e);
                unavailable.report("transient", "The app backend did not accept the audio.");
                return drain(&mut receiver).await;
            }
        };
        info!("Live transcription bridge connected");
        let (mut sink, mut stream) = socket.split();

        // Reader: segments -> transcript-update; errors -> transcription-unavailable; closed -> done.
        let reader_app = app.clone();
        let mut reader = tokio::spawn(async move {
            let mut unavailable = Unavailable { app: reader_app.clone(), reported: false };
            let mut emitted = 0u64;
            while let Some(Ok(message)) = stream.next().await {
                let Message::Text(text) = message else { continue };
                match serde_json::from_str::<SidecarMessage>(text.as_str()) {
                    Ok(SidecarMessage::Segment { is_partial: true, .. }) => {}
                    Ok(SidecarMessage::Segment {
                        text, confidence, audio_start_time, audio_end_time, speaker, speaker_name, ..
                    }) => {
                        if text.trim().is_empty() {
                            continue;
                        }
                        if !SPEECH_DETECTED_EMITTED.swap(true, Ordering::SeqCst) {
                            let _ = reader_app.emit("speech-detected", serde_json::json!({ "message": "Speech activity detected" }));
                        }
                        let update = final_update(&text, confidence, audio_start_time, audio_end_time, speaker, speaker_name);
                        if reader_app.emit("transcript-update", &update).is_ok() {
                            emitted += 1;
                        }
                    }
                    Ok(SidecarMessage::Error { kind, message }) => unavailable.report(&kind, &message),
                    Ok(SidecarMessage::Closed { segments }) => {
                        info!("Live transcription closed: {} segments from the sidecar, {} emitted", segments, emitted);
                        return true;
                    }
                    Err(_) => {}
                }
            }
            false
        });

        let start = serde_json::json!({
            "type": "start", "meeting_id": null, "language": null, "sample_rate": 16000, "channels": 1, "format": "f32le",
        });
        let mut connected = sink.send(Message::Text(start.to_string().into())).await.is_ok();
        let mut seq = 0u64;
        while let Some(chunk) = receiver.recv().await {
            if !connected || chunk.data.is_empty() {
                continue;
            }
            let (header, bytes) = chunk_frames(seq, &chunk);
            seq += 1;
            if sink.send(Message::Text(header.into())).await.is_err()
                || sink.send(Message::Binary(bytes.into())).await.is_err()
            {
                connected = false;
                unavailable.report("transient", "The connection to the app backend was lost.");
            }
        }

        // The pipeline is drained (stop): send `end`, then wait for the last finals and `closed`.
        if connected && sink.send(Message::Text(r#"{"type":"end"}"#.into())).await.is_ok() {
            match tokio::time::timeout(CLOSE_WAIT, &mut reader).await {
                Ok(Ok(true)) => {}
                Ok(_) => unavailable.report("transient", "The connection to the app backend was lost."),
                Err(_) => {
                    warn!("No `closed` from the sidecar within {} s", CLOSE_WAIT.as_secs());
                    reader.abort();
                    unavailable.report("timeout", "The transcription service did not finish in time.");
                }
            }
        } else {
            reader.abort();
        }
        let _ = sink.close().await;
        info!("Live transcription bridge finished: {} chunks sent", seq);
    })
}

/// Format current timestamp (wall-clock time)
fn format_current_timestamp() -> String {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default();
    format!("{:02}:{:02}:{:02}", (now.as_secs() / 3600) % 24, (now.as_secs() / 60) % 60, now.as_secs() % 60)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::audio::recording_state::DeviceType;

    #[test]
    fn ws_url_from_backend_url() {
        assert_eq!(ws_url("http://127.0.0.1:4321"), "ws://127.0.0.1:4321/transcribe");
        assert_eq!(ws_url("http://127.0.0.1:4321/"), "ws://127.0.0.1:4321/transcribe");
    }

    #[test]
    fn chunk_frames_carry_recording_time_and_f32_le() {
        let chunk = AudioChunk { data: vec![0.5; 8000], sample_rate: 16000, timestamp: 12.0, chunk_id: 0, device_type: DeviceType::Microphone };
        let (header, bytes) = chunk_frames(3, &chunk);
        let header: serde_json::Value = serde_json::from_str(&header).unwrap();
        assert_eq!(header["type"], "chunk");
        assert_eq!(header["seq"], 3);
        assert_eq!(header["audio_start_time"], 12.0);
        assert_eq!(header["audio_end_time"], 12.5);
        assert_eq!(header["speech_end"], true);
        assert_eq!(bytes.len(), 8000 * 4);
        assert_eq!(&bytes[..4], &0.5f32.to_le_bytes());
    }

    #[test]
    fn sidecar_messages_parse() {
        let seg: SidecarMessage = serde_json::from_str(r#"{"type":"segment","text":"hi","is_partial":false,"confidence":null,"audio_start_time":1.0,"audio_end_time":2.5,"sequence_id":0}"#).unwrap();
        assert_eq!(seg, SidecarMessage::Segment { text: "hi".into(), is_partial: false, confidence: None, audio_start_time: 1.0, audio_end_time: 2.5, speaker: None, speaker_name: None });
        let named: SidecarMessage = serde_json::from_str(r#"{"type":"segment","text":"hi","is_partial":false,"confidence":null,"audio_start_time":1.0,"audio_end_time":2.5,"sequence_id":0,"speaker":"Speaker 2","speaker_name":"Anna"}"#).unwrap();
        assert!(matches!(named, SidecarMessage::Segment { speaker: Some(ref s), speaker_name: Some(ref n), .. } if s == "Speaker 2" && n == "Anna"));
        let err: SidecarMessage = serde_json::from_str(r#"{"type":"error","kind":"auth","message":"m"}"#).unwrap();
        assert_eq!(err, SidecarMessage::Error { kind: "auth".into(), message: "m".into() });
        let closed: SidecarMessage = serde_json::from_str(r#"{"type":"closed","segments":4}"#).unwrap();
        assert_eq!(closed, SidecarMessage::Closed { segments: 4 });
    }

    #[test]
    fn final_update_has_the_twelve_fields_of_the_event() {
        let u = final_update(" hello ", None, 10.0, 12.5, Some("Speaker 1".into()), None);
        assert_eq!((u.text.as_str(), u.is_partial, u.confidence, u.duration), ("hello", false, 0.85, 2.5));
        assert_eq!((u.audio_start_time, u.audio_end_time, u.chunk_start_time), (10.0, 12.5, 10.0));
        let v = serde_json::to_value(&u).unwrap();
        assert_eq!(v.as_object().unwrap().len(), 12);
        assert_eq!((v["speaker"].as_str(), v["speaker_name"].is_null()), (Some("Speaker 1"), true));
    }
}
