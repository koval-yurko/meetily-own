# Speaker library: design

Date: 2026-12-17. Card "Speakers library". Background, the STT library API and the open technical questions:
[docs/research/speaker-library.md](../../research/speaker-library.md).

## Amendment 2026-12-17 (after the gateway check, owner decision)

The app targets the STT service in `.env` (`stt-a-qwen3-asr-diar`). Its library differs from the published STT-B
spec: no `/v1beta/uploads` and no `file_id`; a sample is the WAV clip sent as the raw body of
`POST /v1beta/speakers/{id}/samples`; `GET .../samples/{sid}/audio` returns the WAV bytes; a listed sample has only
`id`, `speaker_id`, `seconds`, `created`. Batch matching with the `/known` list works unchanged (similarity 0.963
for the right voice). Settings therefore shows a sample's length and date, not its meeting. The text below is
updated where it named uploads.

## Intent

The owner records and imports meetings with the same people again and again. Today each meeting shows
"Speaker 1", "Speaker 2", and the owner types the names again every time. A speaker library keeps named people
with voice samples, so that a transcript gets the names of known voices by itself: live recordings, imports
and re-transcriptions. The owner fills the library after a meeting, from its transcript.

## Goals

1. **Name Speakers dialog: listen to all chunks of a speaker.** Each speaker row gets Prev / Play / Next over all
   chunks of that speaker in the meeting, and a **Save to library** button for the current chunk.
2. **Save to library** stores the chunk as a voice sample of the name in the row. A speaker can have several
   samples.
3. **Settings → Speakers** (new tab): the list of library speakers and their samples. Play a sample, remove a
   sample, rename a speaker, delete a speaker.
4. **Matching:** live recordings (exists already) and imports / re-transcriptions with speakers on show the
   library name for a matched voice.

## Non-goals

- No library copy in the app database. The STT service is the only store.
- No sample from the microphone or from a file in Settings. Samples come only from meeting chunks.
- No re-labelling of old meetings when the library changes.
- No sharing or permissions: everyone with the same STT API key sees the same library.

## Anti-goals (a failure even if it works)

- Uploading a whole meeting recording to the STT service to make a sample. Only the chunk clip leaves the Mac.
- The API key in the frontend, or the frontend calling the STT gateway directly.
- Voice vectors (`known_speakers`) saved to disk or written to logs.
- A recording or an import that fails because the library is unreachable. Without the library the speakers
  stay numbers, as today.

## Constraints

- STT library routes (spec in the research note): key as `x-api-key`; a sample is a 16 kHz mono WAV clip of
  1–30 s and at most 961 044 bytes; at most 10 samples per speaker; a name has 1–40 characters; signed URLs
  last 15 minutes.
- Batch matching uses `POST /v1beta/interactions` with `known_speakers`. The embedding model must fit
  (research note, open question 1). Both open questions are tested on the real gateway before the build of the
  affected part.
- Architecture (AGENTS.md): all external calls and all data go through the Python sidecar; Rust gets no change.
- CSP: playback stays `blob:` URLs from sidecar bytes (`media-src 'self' blob:` exists). Check playback in a
  local `tauri build --debug --no-bundle` build (the dev build ignores the CSP).
- Imports and re-transcriptions send up to 2 hours in 1 request (project decision). The interactions route
  takes "base64 audio, at most 20 MB" (the spec does not say if the limit counts the base64 text). 2 hours of
  the sidecar's 20 kbit/s Opus is about 18 MB, about 24 MB as base64. See "Batch matching" for the fix.

## Approaches

- **A. The STT service keeps the library; the sidecar proxies (chosen by the owner).** The sidecar adds library
  routes that forward to `/v1beta/speakers...` with the key, cuts and uploads chunk clips, and streams sample
  audio back. One store, which live matching already reads.
- **B. The app keeps its own library and syncs it to the service.** Works offline in Settings, but 2 copies get
  out of step (renames, deletes, edits in the STT web UI), and matching still needs the service copy. Rejected.
- **C. The frontend calls the STT gateway directly.** Needs the key in the web view, CORS on the gateway and CSP
  changes, and the sidecar must still cut the clip. Rejected by the owner after the trade-offs.

## Design

### Sidecar (Python)

New module `speaker_library.py` with a router; HTTP calls to the gateway live next to `speaker_library()` in
`stt.py` or in the new module (builder's choice). Errors map to the existing `SttError` kinds (`auth`,
`transient`, ...) and to HTTP errors with a user-friendly message.

| Sidecar route | Gateway calls |
| --- | --- |
| `GET /speaker-library` | `GET /v1beta/speakers` → `{speakers: [{id, name, samples: [{id, seconds, created}]}]}` |
| `PUT /speaker-library/{id}` `{name}` | `PUT /v1beta/speakers/{id}` |
| `DELETE /speaker-library/{id}` | `DELETE /v1beta/speakers/{id}` |
| `DELETE /speaker-library/{id}/samples/{sid}` | `DELETE /v1beta/speakers/{id}/samples/{sid}` |
| `GET /speaker-library/{id}/samples/{sid}/audio` | `GET .../audio` → return the WAV bytes |
| `POST /meetings/{mid}/speakers/library` `{labels, start, end, name}` | see "Save to library" |

`GET /meetings/{mid}/speakers` gets a `chunks` list per label: `[{start, end, text}]`, in time order, only
segments with times. The existing `sample` field can go when the dialog no longer uses it.

The existing clip route `GET /meetings/{mid}/speakers/clip` raises its cap from 8 s to 30 s, so a whole chunk
plays.

**Save to library** (`POST /meetings/{mid}/speakers/library`):

1. Validate: each label exists in the meeting; `name` is 1–40 characters after trim; the meeting has audio;
   `end - start >= 1 s`; the chunk lies inside a transcript line of one of the labels. A chunk over 30 s keeps its first 30 s.
2. Cut the clip with the same ffmpeg call as the clip route (16 kHz mono WAV).
3. Find the library speaker whose name equals `name` (case-insensitive, trimmed; the first in the list when
   several match). None: `POST /v1beta/speakers {name}`. A speaker with 10 samples gives a clear error
   ("Anna already has 10 samples; remove one in Settings → Speakers").
4. `POST /v1beta/speakers/{id}/samples` with the clip as the raw body (`content-type: audio/wav`).
5. (removed: no second upload on this service)
6. Set the meeting name of the labels to `name`: the server merges these labels into `meetings.speaker_names`
   and keeps the other names (my call; not the replace-all write of `PUT /meetings/{mid}/speakers`). The request
   carries all labels of the dialog row (`labels: [...]` instead of `label`), and all of them get the name.
7. Return `{speaker_id, sample_id, name}`.

A failure in steps 3–5 after a new speaker was made leaves an empty speaker in the library. That is accepted;
the user can delete it in Settings.

### Batch matching (imports and re-transcriptions)

In `transcribe_audio`, when `cfg.diarize` is on:

1. Get the library once per job (`POST /v1beta/speakers/known` and `GET /v1beta/speakers`, as live does). On
   failure, log the error kind and go on without a library.
2. With a non-empty library, every part goes to `transcribe_chunk` (`/v1beta/interactions`): part 1 with the
   library as `known_speakers`, later parts with the carry of the part before. Without a library, today's paths
   stay as they are.
3. Size (my call): on this path the parts use 16 kbit/s Opus instead of 20 kbit/s. 2 hours is then about
   14.4 MB, 19.2 MB as base64, so it fits either reading of the 20 MB limit. The part length stays 2 hours.
   Check on the real gateway that a 2-hour part at 16 kbit/s is accepted and that the text quality stays near
   the 20 kbit/s result on the 40-minute test meeting.
4. A gateway label `known:<id>` becomes a normal "Speaker N" label, and the job records `label → library name`.
5. Import: the new meeting gets these names in `speaker_names`. Re-transcription: the kept "Me" / "Others"
   names plus these names.

The library data holds voice vectors: memory only, for the job, never logged.

Speed and cost (my call): matching is always on when speakers are on and the library has speakers; no new
setting. The builder measures 1 job on both routes on the real gateway (research note, open question 3). When
the interactions route takes more than 1.5 times as long, report it to the owner before merging; the owner then
decides on a setting.

### Frontend

**Name Speakers dialog** (`NameSpeakersDialog.tsx`). Each row keeps its name field and gets a chunk player:

```
Speaker 2   [ Anna           ]                         12 lines
  ◀  ▶/■  ▶    chunk 3 / 12 · 0:14:05 · 9.2 s
  "...so the budget for Q1 stays the same..."     [ Save to library ]
```

- A chunk is 1 transcript line of the row's labels, in time order (a row can join several labels with the same
  name).
- Prev / Next move between chunks; Play plays the chunk through the clip route; playing one row stops the other.
- **Save to library** uses the name typed in the row. Disabled when the name is empty, the chunk is under 1 s,
  the meeting has no audio, or the row is "Others" (several voices). "Me" is a normal speaker (owner decision):
  with the owner's name typed, Save to library stores the owner's voice, so imports of files without microphone
  data also show the owner's name. After success the button shows "Saved" for that chunk
  while the dialog is open, and a toast says "Saved to library as Anna".
- 1 line under the rows: "Saved chunks are uploaded to the transcription service as voice samples."
- The dialog's existing Save (names for this meeting) and Undo stay as they are (my call on how they meet):
  after Save to library, the dialog sets the row's name in its own state to the saved name, so a later dialog
  Save writes the same value. Cancel does not take back a library save or its meeting name; the toast of the
  dialog Save offers Undo only for the names that Save changed. A library sample is removed in Settings.

**Settings → Speakers** (new tab in `app/settings/page.tsx`, new component):

```
Anna        3 samples                  [Rename] [Delete]
   ▶  9.2 s   added 14 Dec                   [Remove]
   ▶  6.0 s   added 15 Dec                   [Remove]
Petro       1 sample                   [Rename] [Delete]
```

- Loads `GET /speaker-library` when the tab opens; an error shows a message and a Retry button.
- Rename in place (1–40 characters). Delete speaker and Remove sample ask for confirmation.
- An empty library shows: "Add speakers from a meeting: Name Speakers → Save to library."

### Tests

- Sidecar (pytest, fake gateway): the fake STT server gets the full library routes (raw WAV sample body, audio bytes),
  and `known:<id>` labels on `/v1beta/interactions` when `known_speakers` come in. Tests:
  each proxy route; Save to library (new speaker, existing name, 10-sample limit, short chunk, no audio, gateway
  down); batch matching (names saved for import and re-transcription; library down → numbers only).
- Frontend (vitest, as `name-speakers-dialog.test.tsx`): chunk navigation, Save disabled rules, Save request
  body; Settings tab: list, rename, delete, remove sample, error state.
- A CSP test exists for `media-src`; no new CSP rule is needed.

### Docs

model-interfaces.md sections 2.3 and 3 (library routes now used, batch matching); architecture.md "Speakers".
The "Not used by the app" line drops the speaker routes.

## Left to the builder

- Module layout in the sidecar and component split in the frontend.
- The exact error texts, within the existing style.
- The order of work, with one rule: test open questions 1 and 2 on the real gateway first. When question 1
  fails, batch matching sends the samples with `uri` only; when that also fails, ship goals 1–3 and report
  batch matching as blocked.
