// src/audio/mod.rs
pub mod audio_processing;
pub mod encode;
pub mod ffmpeg;
pub mod vad;

// Modularized device management
pub mod devices;
pub mod capture;
pub mod permissions;

// NEW: Device detection and diagnostics for adaptive buffering
pub mod device_detection;
pub mod diagnostics;
pub mod ffmpeg_mixer;  // NEW: FFmpeg-style adaptive audio mixer

// New simplified audio system
pub mod recording_state;
pub mod pipeline;
pub mod stream;
pub mod recording_manager;
pub mod recording_commands;
pub mod recording_preferences;
pub mod recording_folder;
pub mod recording_saver;
pub mod incremental_saver;  // NEW: Incremental audio saving with checkpoints
pub mod level_monitor;
pub mod simple_level_monitor;
pub mod buffer_pool;
pub mod post_processor;
pub mod device_monitor;  // NEW: Device disconnect/reconnect monitoring
pub mod playback_monitor; // NEW: Playback device detection for BT warnings

// Live transcription bridge to the Python sidecar (WS /transcribe)
pub mod transcription;

// The recording start lock
pub(crate) mod common;

// Shared constants
pub mod constants;

// Audio file selection and validation for the import (the import job runs in the Python sidecar)
pub mod import;

// Meeting detection: call state machine and browser meeting URL matcher
pub mod detection_flow;
pub mod meeting_detection;
pub mod meeting_detector;

pub use devices::{
    default_input_device, default_output_device, device_from_id, get_device_and_config, list_audio_devices,
    parse_audio_device, trigger_audio_permission,
    AudioDevice, DeviceControl, DeviceType,
    LAST_AUDIO_CAPTURE,
};

// Export new simplified components
pub use recording_state::{RecordingState, AudioChunk, ProcessedAudioChunk, AudioError, DeviceType as RecordingDeviceType};
pub use pipeline::{AudioPipelineManager};
pub use stream::{AudioStreamManager};
pub use recording_manager::{RecordingManager};
pub use recording_commands::{
    start_recording, stop_recording,
    is_recording, get_transcription_status, RecordingArgs, TranscriptionStatus, TranscriptUpdate
};
pub use recording_preferences::{
    RecordingPreferences, get_default_recordings_folder
};
pub use recording_saver::RecordingSaver;
pub use level_monitor::{AudioLevelMonitor, AudioLevelData, AudioLevelUpdate};
pub use buffer_pool::{AudioBufferPool, PooledBuffer};
pub use post_processor::{PostProcessor, PostProcessRequest, PostProcessResponse};
pub use encode::{
    encode_single_audio, AudioInput
};
pub use device_monitor::{AudioDeviceMonitor, DeviceEvent, DeviceMonitorType};

// Export device detection and diagnostics
pub use device_detection::{InputDeviceKind, calculate_buffer_timeout};
pub use diagnostics::{
    log_device_capabilities, log_detection_summary, log_buffer_health,
    log_mixer_status, log_performance_summary
};

// Export FFmpeg mixer
pub use ffmpeg_mixer::{FFmpegAudioMixer, BufferStats, RNNOISE_APPLY_ENABLED};

pub use vad::{extract_speech_16k};


// Export audio constants
pub use constants::AUDIO_EXTENSIONS;

