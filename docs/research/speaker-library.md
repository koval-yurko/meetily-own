# Speaker library: research and plan

Status: research, 2026-12-17. Card "Speakers library".

Goal: keep named speakers with voice samples. Live meetings, imports and re-transcriptions then show the
library name for a known voice. The user can add a meeting speaker to the library.

## 1. What exists today (master, PR #26 and #27)

- **Live, read only.** `ListenStream` uses `/v1/listen/speakers`. At the first connection it calls
  `speaker_library()` ([stt.py](../../python-backend/src/meetily_backend/stt.py)):
  `POST /v1beta/speakers/known` and `GET /v1beta/speakers`. It sends `Configure` and maps each
  `SpeakerMatch` to a library name (`speaker_name`). `POST /meetings` saves the last name per label in
  `meetings.speaker_names`. See [model-interfaces.md section 2.3](../architecture/model-interfaces.md).
- **Imports and re-transcriptions: no library.** A recording of up to 2 hours goes to
  `/v1/audio/transcriptions` (no `known_speakers` option). Over 2 hours with speakers on, the chunks go to
  `/v1beta/interactions` with `known_speakers` from the chunk before (`transcribe_chunk`).
- **Name Speakers dialog.** Per meeting names only (`GET/PUT /meetings/{id}/speakers`). It plays a 4–8 s
  16 kHz mono WAV clip that the sidecar cuts with ffmpeg (`/meetings/{id}/speakers/clip`).
- **No UI to see or change the library.** The library is filled today only outside the app (the STT web UI).
- The fake gateway ([fake_stt_server.py](../../python-backend/tests/fakes/fake_stt_server.py)) serves
  `/v1beta/speakers/known` and `GET /v1beta/speakers` only.

## 2. The library API of the STT service

Same gateway and key as the STT. The library routes take the key as `x-api-key`, not as Bearer.
Source: the OpenAPI spec linked in [model-interfaces.md](../architecture/model-interfaces.md) (read 2026-12-17).

| Route | Use |
| --- | --- |
| `GET /v1beta/speakers` | All speakers with their samples (`id`, `name`, `samples[]`: `id`, `file_id`, `start`, `end`, `seconds`) |
| `POST /v1beta/speakers` `{name}` | Add a speaker (name 1–40 chars) |
| `PUT /v1beta/speakers/{id}` `{name}` | Rename |
| `DELETE /v1beta/speakers/{id}` | Delete the speaker and all its samples |
| `POST /v1beta/speakers/{id}/samples` `{file_id, start, end, size_bytes}` | Add a sample: returns a signed PUT URL. The client cuts the clip (16 kHz mono WAV, 1–30 s, at most 961 044 bytes) and uploads it. At most 10 samples per speaker |
| `DELETE /v1beta/speakers/{id}/samples/{sid}` | Delete a sample |
| `GET /v1beta/speakers/{id}/samples/{sid}/audio` | Signed GET URL (15 min) to play a sample |
| `POST /v1beta/uploads` `{name, mime_type, size_bytes}` | Makes a file (`id` = `file_id`) and a signed PUT URL (15 min) |
| `POST /v1beta/speakers/known` `{speakers?}` | Vectors (or signed WAV URLs) of the library and `embedding_model`, for `Configure` |

Batch matching: `/v1beta/interactions` takes `known_speakers` "from the speaker library". A matched library
speaker without a `label` gets the label `known:<speaker id>`; the answer has `speaker_match` with the scores.
`embedding_model` must be the diarization model of that service.

## 3. Proposed design

The STT service stores the library. The app keeps no copy of names, samples or vectors. All calls go through
the sidecar (it has the key); the frontend talks only to the sidecar.

### 3.1 Sidecar: a small library proxy (`speaker_library.py`, new router)

- `GET /speaker-library` → `GET /v1beta/speakers`.
- `POST /speaker-library` `{name}`, `PUT /speaker-library/{id}` `{name}`, `DELETE /speaker-library/{id}`,
  `DELETE /speaker-library/{id}/samples/{sid}`: pass through.
- `GET /speaker-library/{id}/samples/{sid}/audio`: the sidecar downloads the signed URL and returns the WAV
  bytes. The frontend plays it as a `blob:` URL, as Name Speakers does. This needs no CSP change
  (`media-src 'self' blob:` exists; a direct `https:` URL of the bucket would need one).
- `POST /meetings/{id}/speakers/{label}/library` `{speaker_id? , name?}`: "Add to library".
  1. Cut 1 clip of the label from the meeting audio: 16 kHz mono WAV, 10–30 s (reuse the ffmpeg call of
     `speaker_clip`). Take the longest segment(s) of that label; reject under 5 s of speech with a clear error.
  2. When `speaker_id` is empty, `POST /v1beta/speakers {name}`.
  3. `POST /v1beta/uploads` for the clip only, then PUT the clip to the signed URL. The app never uploads the
     whole meeting.
  4. `POST /v1beta/speakers/{id}/samples {file_id, start: 0, end: <clip length>, size_bytes}`, then PUT the
     same clip to the returned URL.
  5. Set `speaker_names[label] = name` for this meeting.

### 3.2 Batch matching for imports and re-transcriptions

When speakers are on and the library has speakers, send each part to `/v1beta/interactions`
(`transcribe_chunk`) instead of `/v1/audio/transcriptions`. Part 1 gets the library from
`POST /v1beta/speakers/known` as `known_speakers`; later parts get the carry as today (it keeps the library
speakers, because the answer lists "the speakers of the request, then the new speakers").
In `transcribe_audio`, a label `known:<id>` becomes the library name; other labels stay "Speaker N".
When the library call fails, the job goes on without names (as live does).

### 3.3 Frontend

- **Settings → Speakers** (new tab): the list of library speakers with their samples; play, rename, delete
  a speaker, delete a sample.
- **Name Speakers dialog**: per row an "Add to library" action: a new speaker (with the typed name) or a new
  sample of an existing speaker (a picker). Hidden for "Me" and "Others" (no single voice) and when the
  meeting has no audio.

### 3.4 Privacy

Samples are voice recordings of meeting participants. They leave the Mac and stay in the STT bucket until the
user deletes them. Show 1 line in the "Add to library" action that says this. Vectors from `/known` stay in
memory only (as today); never log them.

## 4. Open questions (test on the real gateway before the build)

1. **Embedding model of batch matching.** Live uses Nemotron (streaming); batch uses pyannote
   (`setup.diarization`). `/v1beta/speakers/known` gives the vectors of "the current model". If they do not fit
   the batch model, send the samples with `uri` only (no `embedding`) for the batch call. Test: 1 interaction
   with the `/known` list on a file with a library voice; check `speaker_match` and `known:<id>` labels.
2. **`file_id` of a sample.** Check that a sample may point to a file that is only the clip
   (`start: 0`). If the service checks the range against a bigger file, upload the clip as both.
3. **Cost.** `/v1beta/interactions` sends the audio as base64 (at most 20 MB; 2 h of Opus is about 18 MB).
   Check that the time for 1 hour is near the `/v1/audio/transcriptions` time.
4. **Library size limit.** `/known` gives at most 100 speakers. Enough for 1 user; no paging planned.

### Results (2026-12-17, run 2)

The first run (same day) hit the `stt-a-qwen3-asr-diar` service. Run 2 used the `.env` the owner updated at 09:42; its
`STT_BASE_URL` and key are the same as before, and the service answered the same. Synthetic speech only (macOS `say`,
voices Samantha and Daniel, 16 kHz mono).

The service (`https://stt-b.kovalchuk.win`, no path prefix) is not the `gateway.dev` host of the spec. Its
`/openapi.json` is `stt-a-qwen3-asr-diar 0.1.0`; `setup.gpu` is `mps`, the other `setup` fields and `embedding_model`
are empty. It has no `/v1beta/uploads`, `/v1beta/files` or `/v1beta/scores` (404). Live matching was not
re-checked in this card: a plain HTTP GET to a WebSocket route returns 404, which proves nothing, and live speakers
with library names shipped in PR #27. It has `/health`, `/ping`, `/predict`, `/v1/audio/transcriptions`, `/v1beta/interactions` and the speaker routes.

1. **Batch matching works with `embedding` kept.** `/known` for 1 speaker with 1 sample (13.4 s of voice A) gave
   `embedding` only (no `uri`) and `embedding_model: ""`. An interaction on a 168 s two-voice file with that list
   unchanged answered 200 in 12.2 s: all 276 words of voice A got `known:<id>`, voice B got `spk_1`;
   `speaker_match.clusters` scored 0.963 for voice A and 0.136 for voice B. Without `known_speakers`: `spk_1`/`spk_2`,
   no `speaker_match`, 15.4 s. The uri-only variant could not be tried (no `uri` in `/known`). Decision: keep
   `embedding` (Task 4 step 5).
2. **`file_id` does not apply on this service.** `POST /v1beta/speakers/{id}/samples` with the spec's JSON body
   answers 400 "audio does not decode"; it takes the WAV clip itself as the body (`content-type: audio/wav`) and
   answers 201 `{sample: {id, speaker_id, seconds: 13.43, created}}`, with no `file_id`, `start` or `end`.
   `GET .../samples/{sid}/audio` gives the WAV bytes (200, `audio/wav`), not a signed URL. The spec flow
   (upload + `file_id` + `start: 0`) is untested.
3. **Cost: same time.** 11.2 min of 16 kbit/s Opus (1.35 MB): `/v1/audio/transcriptions` (diarize) 44.6 s,
   `/v1beta/interactions` (base64, accepted, diarization) 45.0 s, ratio 1.01. A 33.6 min file got `524` after
   about 126 s on both routes (proxy timeout in front of the service). Only these 2 points were measured. Long
   requests hit this timeout on this service, so the 2-hour parts are a limit of the protocol, not what this service
   delivers today.

## 5. Plan of work (1 PR)

1. Sidecar library proxy and "Add to library" route; fake gateway: the full library routes and uploads.
2. Batch matching (3.2) with tests through the fake gateway (a `known:<id>` label gives the library name).
3. Settings → Speakers tab and the "Add to library" action in Name Speakers; frontend tests.
4. Docs: model-interfaces.md 2.3 and 3, architecture.md "Speakers".
5. Check in the dev app (verify-meetily): add a speaker from a meeting, then re-transcribe and record live
   with that voice. Check sample playback in a local `tauri build --debug --no-bundle` (CSP).

Not planned: a library stored in the app database, recording a sample from the microphone in Settings,
sharing a library between keys.
