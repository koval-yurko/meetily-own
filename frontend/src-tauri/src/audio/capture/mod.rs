// Audio capture implementations module

pub mod microphone;
pub mod backend_config;

pub mod core_audio;

// Re-export capture functionality
pub use core_audio::{CoreAudioCapture, CoreAudioStream};

// Re-export backend configuration
pub use backend_config::{
    AudioCaptureBackend, BackendConfig, BACKEND_CONFIG,
    get_current_backend, set_current_backend
};