# Meetily-Own

Meetily-Own is a fork of [Meetily](https://github.com/Zackriya-Solutions/meetily), the open-source AI meeting assistant by Zackriya Solutions. It records meetings, makes transcripts and writes summaries.

## Why a fork

We want our own version of the app for these reasons:

- **External services instead of local models.** Transcription uses an external speech-to-text service, and summaries use an external LLM. The app downloads and runs no models.
- **A Python backend.** A Python sidecar owns the data and the services (database, summaries, transcription). Rust does only the native work: audio capture, mixing, VAD, the recording file, the tray and the permissions.
- **macOS only.** The app supports macOS on Apple Silicon. Windows and Linux are removed.
- **Our own releases and updates.** Each commit to `master` publishes a signed release, and the app updates from this repository.
- **Installs next to Meetily.** The app has its own name, bundle identifier and data folder, so you can install both apps on the same Mac.

The refactor is finished (December 2026). See the [refactor plan](docs/architecture/refactor-plan.md) and the [system design](docs/architecture/system-design.md).

## Install

Download the latest `Meetily-Own_*_aarch64.dmg` from [Releases](https://github.com/koval-yurko/meetily-own/releases). The app checks this repository for updates.

To build from source, see [Building](docs/BUILDING.md).

Downloaded DMGs are signed with a Developer ID but not notarized. On the first start, macOS blocks the app. Open **System Settings → Privacy & Security**, click **Open Anyway** next to Meetily-Own, and confirm. You do this only once; updates inside the app do not show this warning.

## Features

### Record and transcribe live

Record the microphone and the system audio together. The app saves the mixed audio as `audio.mp4` and sends the speech to your speech-to-text (STT) service, so the transcript shows while you talk. If the service is not available, the recording continues and you can re-transcribe the meeting later.

<p align="center">
    <img src="docs/screenshots/recording.png" width="650" alt="A recording with its live transcript" />
</p>

### Summaries with your own LLM

Generate a summary of a meeting with any OpenAI-compatible endpoint: a summary, key decisions and action items, from a template you choose. You can edit the summary and copy it.

<p align="center">
    <img src="docs/screenshots/summary.png" width="650" alt="A meeting transcript with its summary" />
</p>

### Your services, your keys

Set the STT gateway and the LLM endpoint in Settings. The API keys are stored in the macOS Keychain. Pin a default summary language and keep up to 5 languages for a quick switch, or let the app use the language of the transcript.

<p align="center">
    <img src="docs/screenshots/settings-summary.png" width="650" alt="Summary settings" />
</p>

### Import and re-transcribe

Import an audio file to make a new meeting: use **Import Audio** in the sidebar, or drop the file on the window. Import is not available while a recording runs.

Re-transcribe a recorded meeting, for example with another language: use **Enhance** above the transcript. The new transcript replaces the old one. If the meeting has a summary, the app tells you to generate it again.

### Your data stays on your Mac

The meetings database, the recordings and the transcripts stay on your Mac. The app sends audio only to your STT service and transcripts only to your LLM endpoint. Analytics are off until you turn them on.

## License

MIT. See [LICENSE.md](LICENSE.md). Based on [Meetily](https://github.com/Zackriya-Solutions/meetily) by Zackriya Solutions.
