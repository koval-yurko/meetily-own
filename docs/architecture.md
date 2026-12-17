# System Architecture

Meetily is a desktop application for macOS on Apple Silicon. It is built with [Tauri](https://tauri.app/). The app has 3 parts: a Next.js UI, a Rust/Tauri core, and a Python sidecar (`meetily-own-backend`). The app downloads and runs no models. Transcription and summaries use external services through the Python sidecar.

For the full design, see [system-design.md](architecture/system-design.md) and the [external STT and LLM interfaces](architecture/model-interfaces.md).

## High-Level Architecture Diagram

```mermaid
graph TD
    subgraph "User Interface"
        A[Next.js Frontend]
    end

    subgraph "Rust Core (Tauri)"
        B[Tauri Core]
        C[Audio capture, mixing and VAD]
        D[Recording to file with ffmpeg]
        E[Transcription bridge]
    end

    subgraph "Python Sidecar (meetily-own-backend)"
        F[Meetings API and SQLite database]
        G[STT client]
        H[Summary and LLM client]
    end

    STT[(External STT service)]
    LLM[(External LLM service)]

    A -- Tauri commands --> B
    B -- Tauri events --> A
    A -- HTTP --> F
    A -- HTTP --> H
    B -- Manages --> C
    C --> D
    C -- VAD speech --> E
    E -- WS /transcribe --> G
    G --> STT
    H --> LLM
```

## Component Details

### Frontend (Next.js)

*   Provides the user interface for meetings, transcripts, summaries and settings.
*   Calls Rust through Tauri commands and listens to Tauri events.
*   Calls the Python sidecar over HTTP for meetings, summaries and settings. The command `get_backend_url` gives the sidecar URL and token.

### Rust Core

*   **Tauri Core:** manages the window, the tray, commands and events. It starts and supervises the Python sidecar ([backend_sidecar.rs](../frontend/src-tauri/src/backend_sidecar.rs)).
*   **Audio:** captures the microphone (cpal) and the system audio (Core Audio). It mixes the 2 streams and selects speech with Silero VAD.
*   **Recording:** saves the mixed audio to a file with the bundled `ffmpeg`.
*   **Transcription bridge:** [bridge.rs](../frontend/src-tauri/src/audio/transcription/bridge.rs) sends each VAD speech chunk to the sidecar and emits the transcript as Tauri events.
*   **Native helpers:** [api.rs](../frontend/src-tauri/src/api/api.rs) opens the meeting folder and the data folder in Finder. Rust has no database code.

### Python Sidecar

*   Lives in [python-backend/](../python-backend/). The app bundles it as a frozen binary.
*   Owns the SQLite database and the meetings API. On the first launch it creates the database, or imports the database of an older Meetily install ([database_setup.py](../python-backend/src/meetily_backend/database_setup.py)).
*   Sends audio to the external STT service: live (`WS /transcribe`), batch re-transcription, and audio file import.
*   Generates summaries with an external OpenAI-compatible LLM.

## Frontend and Native Communication

The supported application uses Tauri commands and events, and the HTTP API of the Python sidecar in `python-backend/`.

- Frontend code calls Rust commands with `invoke` from `@tauri-apps/api/core`. Command registration lives in [lib.rs](../frontend/src-tauri/src/lib.rs); implementations delegate to the relevant Rust service.
- Rust emits events through Tauri, and frontend listeners update React state. Check the current command arguments and event payloads before changing either side of the interface.
- [SidebarProvider.tsx](../frontend/src/components/Sidebar/SidebarProvider.tsx) manages meeting navigation and summary polling, and uses the recording-state context. Preserve the existing state ownership rather than introducing a second source of truth.

## Audio Pipeline

[pipeline.rs](../frontend/src-tauri/src/audio/pipeline.rs) receives asynchronous microphone and system-audio chunks, converts input to mono, resamples when necessary, and buffers samples for mixing.

The mixed audio has two consumers with different requirements:

- **Recording:** mixed audio is sent to [recording_saver.rs](../frontend/src-tauri/src/audio/recording_saver.rs), which uses incremental saving and tracks recording metadata and transcript segments.
- **Transcription:** [vad.rs](../frontend/src-tauri/src/audio/vad.rs) selects speech segments and resamples them for the transcription bridge. Silence filtering must not remove audio from the recording output.

Before the mix, the pipeline also keeps the loudness of each track per 20 ms frame ([mic_activity.rs](../frontend/src-tauri/src/audio/mic_activity.rs)). At stop, the saver writes the times when the microphone was active to `mic_activity.json` in the recording folder. It changes neither audio output.

The input-processing target is 48 kHz; VAD-selected transcription segments are sent at 16 kHz. Timing and buffering settings belong to the implementation, so inspect the current code rather than assuming a fixed mixing-window duration. During shutdown, the pipeline drains its channel and flushes remaining speech before completing.

For audio changes, start in the relevant subsystem:

- Device discovery and platform configuration: [devices/](../frontend/src-tauri/src/audio/devices/).
- Stream capture and platform integration: [capture/](../frontend/src-tauri/src/audio/capture/) and [stream.rs](../frontend/src-tauri/src/audio/stream.rs).
- Recording lifecycle: [recording_manager.rs](../frontend/src-tauri/src/audio/recording_manager.rs) and [recording_commands.rs](../frontend/src-tauri/src/audio/recording_commands.rs).
- Mixing and speech segmentation: [pipeline.rs](../frontend/src-tauri/src/audio/pipeline.rs) and [vad.rs](../frontend/src-tauri/src/audio/vad.rs).
- Transcript emission: [transcription/bridge.rs](../frontend/src-tauri/src/audio/transcription/bridge.rs).

## Transcription and Summaries

The app has no local speech or language models. The Python sidecar calls external services:

- **Live transcription:** the bridge sends each VAD speech chunk to the sidecar over `WS /transcribe`. The sidecar streams it to the STT service. The bridge emits each final segment as the `transcript-update` event.
- **STT errors:** the bridge emits `transcription-unavailable`. The recording continues.
- **Re-transcription and import:** the sidecar runs these as batch jobs ([transcription_jobs.py](../python-backend/src/meetily_backend/transcription_jobs.py)). Rust only opens the file dialog and validates the file ([import.rs](../frontend/src-tauri/src/audio/import.rs)).
- **Speakers:** the sidecar labels each saved segment ([speakers.py](../python-backend/src/meetily_backend/speakers.py)). A segment that is at least half inside the `mic_activity.json` times is "Me". Other segments get the diarization label ("Speaker N": live from `/v1/listen/speakers`, in imports and re-transcriptions only with diarize on), else "Others". Speakers that match the speaker library of the STT service get its name: live, and in imports and re-transcriptions with speakers on ([model interfaces 2.3](architecture/model-interfaces.md#23-speakers-get-v1listenspeakers-websocket-and-the-speaker-library) and [3.3](architecture/model-interfaces.md#33-chunks-of-a-recording-over-2-hours-post-v1betainteractions)). The user names the labels per meeting in the Name Speakers dialog (`meetings.speaker_names`); the names show in the transcript, the export and the summary input. In Name Speakers the user plays each chunk of a speaker, and **Save to library** adds the current chunk as a voice sample of the name ([speakers.py](../python-backend/src/meetily_backend/speakers.py)). Settings → Speakers lists the library: play or remove a sample, rename or delete a speaker ([speaker_library.py](../python-backend/src/meetily_backend/speaker_library.py)).
- **Summaries:** the sidecar sends the transcript to an OpenAI-compatible LLM ([summary.py](../python-backend/src/meetily_backend/summary.py), [llm.py](../python-backend/src/meetily_backend/llm.py)).

The STT and LLM endpoints are set in Settings. See [model-interfaces.md](architecture/model-interfaces.md) for the protocols. See the [build instructions](BUILDING.md) for setup.
