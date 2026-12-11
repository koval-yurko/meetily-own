# Meetily-Own

Meetily-Own is a fork of [Meetily](https://github.com/Zackriya-Solutions/meetily), the open-source AI meeting assistant by Zackriya Solutions. It records meetings, makes transcripts and writes summaries.

## Why a fork

We want our own version of the app for these reasons:

- **External services instead of local models.** Transcription uses an external speech-to-text service, and summaries use an external LLM. The app downloads and runs no models.
- **A Python backend.** A Python sidecar will replace most of the Rust backend logic (database, summaries, transcription).
- **macOS only.** The app supports macOS on Apple Silicon. Windows and Linux are removed.
- **Our own releases and updates.** Each commit to `master` publishes a signed release, and the app updates from this repository.
- **Installs next to Meetily.** The app has its own name, bundle identifier and data folder, so you can install both apps on the same Mac.

The work is in progress. See the [refactor plan](docs/architecture/refactor-plan.md) and the [system design](docs/architecture/system-design.md).

## Install

Download the latest `Meetily-Own_*_aarch64.dmg` from [Releases](https://github.com/koval-yurko/meetily-own/releases). The app checks this repository for updates.

To build from source, see [Building](docs/BUILDING.md).

## Key Features in Action

> This section shows the features from the original Meetily. Some of them change during the refactor: local Whisper and Parakeet models and GPU acceleration are removed.


### 🎯 Local Transcription

Transcribe meetings entirely on your device using **Whisper** or **Parakeet** models. No cloud required.

<p align="center">
    <img src="docs/home.png" width="650" style="border-radius: 10px;" alt="Meetily Demo" />
</p>

### 📥 Import & Enhance `Beta`

Import existing audio files to generate transcripts, or enhance to re-transcribe any recorded meeting with a different model or language, all processed locally.

> Contributed by [Jeremi Joslin](https://github.com/jeremi), improved by [Vishnu P S](https://github.com/p-s-vishnu) and [Mohammed Safvan](https://github.com/mohammedsafvan)

<p align="center">
    <img src="docs/meetily-export.gif" width="650" style="border-radius: 10px;" alt="Import and Enhance" />
</p>

### 🤖 AI-Powered Summaries

Generate meeting summaries with your choice of AI provider. **Ollama** (local) is recommended, with support for Claude, Groq, OpenRouter, and OpenAI.

<p align="center">
    <img src="docs/summary.png" width="650" style="border-radius: 10px;" alt="Summary generation" />
</p>

<p align="center">
    <img src="docs/editor1.png" width="650" style="border-radius: 10px;" alt="Editor Summary generation" />
</p>

### 🔒 Privacy-First Design

All data stays on your machine. Transcription models, recordings, and transcripts are stored locally.

<p align="center">
    <img src="docs/settings.png" width="650" style="border-radius: 10px;" alt="Local Transcription and storage" />
</p>

### 🌐 Custom OpenAI Endpoint Support

Use your own OpenAI-compatible endpoint for AI summaries. Perfect for organizations with custom AI infrastructure or preferred providers.

<p align="center">
    <img src="docs/custom.png" width="650" style="border-radius: 10px;" alt="Custom OpenAI Endpoint Configuration" />
</p>

### 🎙️ Professional Audio Mixing

Capture microphone and system audio simultaneously with intelligent ducking and clipping prevention.

<p align="center">
    <img src="docs/audio.png" width="650" style="border-radius: 10px;" alt="Device selection" />
</p>

### ⚡ GPU Acceleration

Acceleration depends on the platform and build you use:

- **macOS packages:** Metal and CoreML are enabled automatically.
- **Windows packages:** Whisper is built with Vulkan support.
- **Linux:** Build from source with the acceleration configuration appropriate for your system.

CUDA is available through an appropriately configured NVIDIA source build; the standard Windows installer does not select it automatically.

## License

MIT. See [LICENSE.md](LICENSE.md). Based on [Meetily](https://github.com/Zackriya-Solutions/meetily) by Zackriya Solutions.
