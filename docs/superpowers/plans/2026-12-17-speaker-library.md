# Speaker Library Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the owner build a speaker library (names + voice samples on the STT service) from meeting chunks, manage it in Settings, and get library names in imports and re-transcriptions.

**Architecture:** The STT service stores the library. The Python sidecar gets a library client and proxy routes (`speaker_library.py`), a Save-to-library route next to the meeting speaker routes (`speakers.py`), and library matching in the batch job (`transcription_jobs.py` through `/v1beta/interactions`). The frontend changes the Name Speakers dialog (chunk player + Save) and adds a Settings → Speakers tab. Rust does not change.

**Tech Stack:** Python 3 / FastAPI / httpx / pytest (fake gateway on a real port) in `python-backend/`; Next.js / React / `bun test` with `react-test-renderer` in `frontend/`.

**Spec:** [docs/superpowers/specs/2026-12-17-speaker-library-design.md](../specs/2026-12-17-speaker-library-design.md) (approved 2026-12-17). Background and the gateway API: [docs/research/speaker-library.md](../../research/speaker-library.md).

## Global Constraints

- Target service (owner decision 2026-12-17, Task 0): the STT service in `.env` (`stt-a-qwen3-asr-diar`). Its library has no `/v1beta/uploads` and no `file_id`: a sample is added by `POST /v1beta/speakers/{id}/samples` with the WAV clip as the raw request body (`content-type: audio/wav`), answer 201 `{"sample": {"id", "speaker_id", "seconds", "created"}}`; `GET .../samples/{sid}/audio` returns the WAV bytes. Listed samples have only `id`, `speaker_id`, `seconds`, `created`. This replaces every uploads / `file_id` / signed-URL step below.
- Library routes of the gateway take the key as `x-api-key`, never `Authorization: Bearer`.
- Sample clip: 16 kHz mono WAV, 1–30 s, at most 961 044 bytes; at most 10 samples per speaker; speaker name 1–40 characters after trim.
- Only the chunk clip leaves the Mac. Never upload the meeting recording to make a sample.
- Voice vectors (`known_speakers`, carry) stay in memory for 1 job or 1 recording. Never write them to disk or logs.
- A library failure never fails a recording, import or re-transcription: log the error kind, the speakers stay numbers.
- The frontend talks only to the sidecar (`backendFetch` / `backendResponse`). No API key and no gateway URL in the frontend.
- Playback uses `blob:` URLs of bytes from the sidecar (`media-src 'self' blob:` exists). Do not add CSP rules.
- Imports and re-transcriptions keep parts of up to 2 hours (`PART_SECONDS = 7200`). On the library path the parts use 16 kbit/s Opus (`"16k"`).
- Rust (`frontend/src-tauri`) gets no change. No new dependencies.
- Prose in docs and UI text: short, plain sentences, as the existing UI text.
- Commit only when the owner has authorized commits for this card (AGENTS.md). Until then, the "Commit" steps mean: stage the files and leave them uncommitted.

## Review Focus

1. A typed name that differs from a library name only in case or spaces ("anna ", "ANNA") goes to the existing speaker, not a new one. Test: Task 3, `test_save_to_library_matches_the_name_without_case_and_spaces`.
2. A Save request whose start/end is not inside a transcript line of the given labels (a stale dialog, a crafted request) is refused with 400 and nothing is uploaded. Test: Task 3, `test_save_to_library_refuses_a_chunk_outside_the_labels`.
3. The library is unreachable (gateway 503 or wrong key) during an import with speakers on: the job completes with "Speaker N" labels. Test: Task 4, `test_import_without_a_reachable_library_keeps_numbers`.
4. Settings with a wrong STT key: the tab shows the sidecar's error text and a Retry button, not an empty list. Test: Task 6, `error state shows the message and Retry loads again`.
5. Rename to an empty or 41-character name is refused by the sidecar with 400 before any gateway call. Test: Task 2, `test_rename_validates_the_name`.

---

### Task 0: Gateway checks (open questions 1–3)

Throwaway check against the real gateway; nothing of it is committed except the results in the research note.

**Files:**
- Modify: `docs/research/speaker-library.md` (section 4: write each result with the date)
- Throwaway: a script under `/tmp/` (not in the repo)

**Interfaces:**
- Produces: the decision for Task 4 step 5 (`embedding` kept or stripped from library samples on the batch path) and for Task 3 step 3 (sample `file_id` = the clip upload).

- [ ] **Step 1:** Make sure the worktree has `.env` (if missing: `cp /Users/koval/dev/test/meetily-own/.env .env`; never print or read it). Write a script that loads `STT_BASE_URL` and `STT_STREAM_API_KEY` from `.env` without printing them and uses httpx with `x-api-key`.
- [ ] **Step 2: Sample from a clip-only file (question 2).** Make a synthetic 10 s 16 kHz mono WAV (`ffmpeg -f lavfi -i "sine=f=220:d=10" -ar 16000 -ac 1`), or use the owner-approved test voice from the fake-gateway fixtures. Run: `POST /v1beta/speakers {"name":"zz-test"}` → `POST /v1beta/uploads` → PUT → `POST /v1beta/speakers/{id}/samples {file_id, start:0, end:10, size_bytes}` → PUT → `GET /v1beta/speakers`. Expected: the sample is listed with `seconds` ≈ 10.
- [ ] **Step 3: Batch matching (question 1).** Use the synthetic 40-minute 5-voice test meeting from the 2026-12-15 measurement if it is in the main checkout; else ask the owner for a test file. Add 1 sample of 1 voice to `zz-test`, then `POST /v1beta/speakers/known {"speakers":[id]}` and send 1 interaction with that list as `known_speakers` and its `embedding_model`. Expected: a `known:<id>` label and a `speaker_match` entry. If the service answers an embedding-model error, repeat with `embedding` removed from each sample (only `id` and `uri`), and without `embedding_model`.
- [ ] **Step 4: Size and speed (question 3 and the 16k call).** Encode the test meeting with `-c:a libopus -b:a 16k`; send it once to `/v1/audio/transcriptions` and once to `/v1beta/interactions` (base64). Write down both times and whether the interactions answer is accepted. Expected: accepted; time ratio ≤ 1.5.
- [ ] **Step 5:** Delete `zz-test` (`DELETE /v1beta/speakers/{id}`) and any test upload. Write the 3 results into section 4 of the research note.
- [ ] **Step 6:** If step 3 fails with and without `embedding`, stop Task 4 and report batch matching as blocked to the owner (spec "Left to the builder"). If the ratio in step 4 is above 1.5, tell the owner before Task 4 is merged.

---

### Task 1: Fake gateway — the full library

**Files:**
- Modify: `python-backend/tests/fakes/fake_stt_server.py`
- Test: `python-backend/tests/test_speaker_library.py` (new; only the fake checks of this task)

**Interfaces:**
- Produces (fake state on `server.state`): `library: dict[str, dict]` (id → `{"id","name","created","samples":[{"id","speaker_id","seconds","created"}]}`), seeded with `LIBRARY_ID` "Anna" with 1 sample whose voice is `"voice-a"`; `sample_audio: dict[str, bytes]` (sample id → WAV bytes, seeded with a short WAV for Anna's sample); `library_down: bool` (True: every `/v1beta/speakers*` route answers 503). `reset` restores the seed.
- Produces (fake routes, all under `/modal`, all need `x-api-key: GOOD_KEY`): `GET /v1beta/speakers`, `POST /v1beta/speakers {name}` (201), `PUT /v1beta/speakers/{id} {name}`, `DELETE /v1beta/speakers/{id}`, `POST /v1beta/speakers/{id}/samples` with the raw WAV body (201, `{"sample": {"id","speaker_id","seconds","created"}}`, `seconds` from the WAV header; 400 when the speaker has 10 samples, the body is over 961044 bytes or does not decode), `DELETE /v1beta/speakers/{id}/samples/{sid}`, `GET /v1beta/speakers/{id}/samples/{sid}/audio` (the stored WAV bytes, `audio/wav`), `POST /v1beta/speakers/known` (built from `library`: speakers with samples, each sample `{"id", "embedding": <voice>}`, `embedding_model: "fake-embedding"`).
- `/v1beta/interactions`: a known speaker without `label` gets `known:<id>` (also in the recorded `interaction_calls` labels); the fake voice of a known speaker is its first sample's `embedding`. Library speakers keep the existing turn-taking behavior, so a file of 2 voices with Anna = `"voice-a"` gives `known:<LIBRARY_ID>` for voice a and `spk_1` for voice b.

- [ ] **Step 1: Write the failing tests** in `tests/test_speaker_library.py` against the fake directly with httpx (`server.url`): `test_fake_library_create_sample_and_list` (create "Petro", POST a 4 s WAV as the sample body, list shows 1 sample with `seconds` = 4, the audio route returns the same bytes); `test_fake_library_refuses_bearer` (Bearer only → 401); `test_fake_interactions_label_library_speakers` (post `known` from `/known` → words of voice a carry `known:11111111-...`).
- [ ] **Step 2:** Run `cd python-backend && uv run pytest tests/test_speaker_library.py -q`. Expected: FAIL (404 on the new routes).
- [ ] **Step 3:** Implement the routes and state in the fake. Change the `/known` seed sample embedding from `"AAAA"` to `"voice-a"`.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: all pass, including the existing live-speaker tests (the live fake sends SpeakerMatch for `LIBRARY_ID` on its own rule; fix any test that read the old seed).
- [ ] **Step 5: Commit** `test(sidecar): fake STT gateway serves the full speaker library`.

---

### Task 2: Sidecar library client and proxy routes

**Files:**
- Create: `python-backend/src/meetily_backend/speaker_library.py`
- Modify: `python-backend/src/meetily_backend/app.py` (include the router after `speakers.router`)
- Test: `python-backend/tests/test_speaker_library.py`

**Interfaces:**
- Consumes: `stt.SttConfig`, `stt.SttError`, `stt._raise_for(response, what)`, `stt.LIBRARY_TIMEOUT`, `stt_settings.load_config(db).config()`.
- Produces (module functions, all `async`, all take `cfg: SttConfig` first, all raise `SttError`):
  - `list_speakers(cfg) -> list[dict]` — the `speakers` list of `GET /v1beta/speakers`.
  - `create_speaker(cfg, name: str) -> dict`
  - `rename_speaker(cfg, speaker_id: str, name: str) -> None`
  - `delete_speaker(cfg, speaker_id: str) -> None`
  - `delete_sample(cfg, speaker_id: str, sample_id: str) -> None`
  - `sample_audio(cfg, speaker_id: str, sample_id: str) -> bytes` — the WAV bytes of `GET .../audio`.
  - `add_sample(cfg, speaker_id: str, clip: bytes) -> dict` — `POST .../samples` with the clip as the raw body (`content-type: audio/wav`); returns the `sample` dict.
  - `valid_name(name: str) -> str` — trimmed name, or `HTTPException(400, "A speaker name has 1 to 40 characters.")`.
  - `http_error(e: SttError) -> HTTPException` — `bad_request` → 400, everything else → 502; detail = `str(e)`.
- Produces (routes): `GET /speaker-library` → `{"speakers": [{"id","name","samples":[{"id","seconds","created"}]}]}`; `PUT /speaker-library/{id}` `{name}` → `{"ok": true}`; `DELETE /speaker-library/{id}`; `DELETE /speaker-library/{id}/samples/{sid}`; `GET /speaker-library/{id}/samples/{sid}/audio` → `audio/wav` bytes.

- [ ] **Step 1: Write the failing tests** (use the `client`, `server`, `reset` fixtures from `test_transcription`, and `configure` as in `test_speakers.py`):
  - `test_library_list_rename_delete` — list has "Anna" with 1 sample; rename to "Anna K" → list shows "Anna K"; delete the sample → 0 samples; delete the speaker → empty list.
  - `test_sample_audio_is_the_uploaded_wav` — `GET /speaker-library/{LIBRARY_ID}/samples/{sid}/audio` → 200, `audio/wav`, body = the seeded bytes.
  - `test_rename_validates_the_name` — `""`, `"   "` and `"x" * 41` → 400, and the fake's `library` is unchanged (no gateway call).
  - `test_library_errors_are_readable` — wrong key → 502 with the `auth` message from `stt.MESSAGES`; `server.state.library_down = True` → 502.
- [ ] **Step 2:** Run `uv run pytest tests/test_speaker_library.py -q`. Expected: FAIL (404 on `/speaker-library`).
- [ ] **Step 3:** Implement `speaker_library.py` with the functions and routes above; 1 `httpx.AsyncClient(timeout=LIBRARY_TIMEOUT)` per call, as `stt.speaker_library` does. Log only the error kind and the status, never the response body of `/known`.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sidecar): speaker library routes (list, rename, delete, sample audio)`.

---

### Task 3: Meeting chunks, 30 s clips and Save to library

**Files:**
- Modify: `python-backend/src/meetily_backend/speakers.py`
- Test: `python-backend/tests/test_speakers.py`

**Interfaces:**
- Consumes: `speaker_library.list_speakers`, `create_speaker`, `add_sample`, `valid_name`, `http_error` (Task 2).
- Produces:
  - `GET /meetings/{id}/speakers` rows: `{"label","name","segments","chunks":[{"start","end","text"}]}` (chunks in time order, only segments with `audio_end_time > audio_start_time`). The `sample` field and `_sample`, `SAMPLE_MIN_S` are removed.
  - `CLIP_MAX_S = 30.0` replaces `SAMPLE_MAX_S` in the clip route.
  - `async def cut_clip(request_app, audio: Path, start: float, seconds: float) -> bytes` — the ffmpeg call moved out of `speaker_clip`; raises `HTTPException(500, "The audio sample could not be cut.")` on failure.
  - `POST /meetings/{id}/speakers/library` body `LibrarySave(labels: list[str], start: float, end: float, name: str)` → `{"speaker_id","sample_id","name"}`.

- [ ] **Step 1: Write the failing tests** (fake gateway, `@needs_ffmpeg` where audio is cut):
  - `test_speakers_list_their_chunks` — meeting with lines (0–4 s "t0", 6–10 s "t1") of 1 label → `chunks == [{"start":0.0,"end":4.0,"text":"t0"}, {"start":6.0,"end":10.0,"text":"t1"}]`; no `sample` key.
  - Update `test_clip_is_a_short_wav` → `test_clip_is_at_most_30_s`: a 40 s recording, `start=1, end=39` → body length ≤ `44 + 16000*2*30 + 1024`. Remove `test_sample_is_4_to_8_seconds_of_the_speaker`.
  - `test_save_to_library_makes_a_new_speaker` — labels `["Speaker 2"]`, chunk 6–10, name "Petro" → 200; fake library has "Petro" with 1 sample of ≈ 4 s; `GET /meetings/{id}/speakers` shows name "Petro" for "Speaker 2"; other names of the meeting are unchanged.
  - `test_save_to_library_matches_the_name_without_case_and_spaces` — name `" anna "` → the sample goes to `LIBRARY_ID` (now 2 samples); no new speaker.
  - `test_save_to_library_keeps_the_first_30_s` — a 40 s line → the sample has `seconds` = 30.
  - `test_save_to_library_refuses_a_chunk_outside_the_labels` — start/end of a line of another label, an unknown label, and `end - start < 1` → 400; no sample is added to the fake library.
  - `test_save_to_library_refuses_without_audio` → 404 "This meeting has no audio file".
  - `test_save_to_library_reports_the_10_sample_limit` — Anna with 10 samples → 400 whose detail names "Anna" and "Settings → Speakers"; no sample added.
  - `test_save_to_library_with_the_library_down` → 502; the meeting names are unchanged.
- [ ] **Step 2:** Run `uv run pytest tests/test_speakers.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement. Order inside the route: validate (labels exist; `valid_name`; audio exists; the chunk lies inside a line of 1 of the labels; length ≥ 1 s) → `list_speakers` → pick the first speaker whose `name.strip().casefold()` equals the name's → if it has 10 samples raise `HTTPException(400, f"{name} already has 10 samples. Remove one in Settings → Speakers.")` → `cut_clip(min(end - start, 30))` → `create_speaker` when none matched → `add_sample` → merge `{label: name for label in labels}` into `meetings.speaker_names` in 1 transaction. Map `SttError` with `http_error`.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(sidecar): speaker chunks, 30 s clips and Save to library`.

---

### Task 4: Library matching in imports and re-transcriptions

**Files:**
- Modify: `python-backend/src/meetily_backend/transcription_jobs.py`
- Test: `python-backend/tests/test_speakers.py`

**Interfaces:**
- Consumes: `stt.speaker_library(cfg) -> (configure: dict, names: dict[str, str])` (exists; `configure` has `known_speakers` and `embedding_model`); `BatchSTT.transcribe_chunk(path, cfg, carry)` (exists).
- Produces:
  - `LIBRARY_OPUS_BITRATE = "16k"`; `split_to_parts(ffmpeg, source, workdir, bitrate: str = OPUS_BITRATE)`.
  - `transcribe_audio(...) -> tuple[list[SttSegment], float, dict[str, str]]` — the 3rd value maps "Speaker N" → library name. Both callers (import `work`, re-transcription `work`) take it.

- [ ] **Step 1: Write the failing tests:**
  - `test_import_gives_library_names` — diarize on, 25 s file (2 voices, voice a = Anna) → `batch_calls == []`, 1 interaction call whose recorded known labels are `[f"known:{LIBRARY_ID}"]`; transcript rows of voice a show name "Anna", voice b "Speaker 2"; the meeting's `speaker_names` has the Anna entry.
  - `test_import_with_an_empty_library_uses_the_openai_route` — `server.state.library = {}` → 1 `batch_calls` entry, no interaction call (today's path).
  - `test_import_without_a_reachable_library_keeps_numbers` — `library_down = True` → job completes; labels "Speaker 1/2", no names.
  - `test_import_without_speakers_does_not_read_the_library` — diarize off → `library_calls == 0`.
  - `test_retranscription_gets_library_names_and_keeps_me` — names `{"Me": "Yurii"}` kept, Anna added for her label.
  - `test_library_path_uses_16k_parts` — monkeypatch `split_to_parts` to record `bitrate` → `"16k"` with a library, `"20k"` without.
- [ ] **Step 2:** Run `uv run pytest tests/test_speakers.py -q`. Expected: the new tests FAIL.
- [ ] **Step 3:** Implement in `transcribe_audio`: when `cfg.diarize`, call `stt.speaker_library(cfg)` before the split (on `SttError`, `httpx.HTTPError`, `ValueError`, `KeyError`: log `"Batch: no speaker library (%s)"` with the kind and go on without). With a non-empty `known_speakers`: split with `LIBRARY_OPUS_BITRATE`, start `carry = {"known_speakers": ..., "embedding_model": ...}` and send every part through `transcribe_chunk`. When numbering a gateway label that starts with `known:`, record `names[speaker_n] = library_names[id]` (skip unknown ids). Import: insert `speaker_names` with these names. Re-transcription: `kept` names plus these names.
- [ ] **Step 4:** Run `uv run pytest -q`. Expected: PASS, including `test_import_up_to_2_hours_is_1_compressed_request` (its fake library must be empty: set `server.state.library = {}` in that test).
- [ ] **Step 5 (only if Task 0 step 3 needed it):** strip `embedding` and `embedding_model` from the library carry of part 1; add the assertion to `test_import_gives_library_names`.
- [ ] **Step 6: Commit** `feat(sidecar): library names in imports and re-transcriptions`.

---

### Task 5: Name Speakers dialog — chunk player and Save to library

**Files:**
- Modify: `frontend/src/components/MeetingDetails/NameSpeakersDialog.tsx`
- Test: `frontend/tests/components/name-speakers-dialog.test.tsx`

**Interfaces:**
- Consumes: `GET {path}` rows with `chunks` (Task 3); `GET {path}/clip?start&end`; `POST {path}/library` `{labels, start, end, name}` → `{speaker_id, sample_id, name}`.
- Produces: `Speaker` type `{label, name, segments, chunks: {start: number; end: number; text: string}[]}`; `Row` gets `chunks` (all labels' chunks merged, sorted by `start`) instead of `sample`.

- [ ] **Step 1: Write the failing tests** (replace `sample` in the mock data with `chunks`; extend the backend mock to answer the POST):
  - `Prev and Next move between the chunks of a row` — row with 3 chunks: the counter reads `chunk 1 / 3`, Next → `chunk 2 / 3` and the chunk text shows; Prev at 1 is disabled, Next at 3 is disabled.
  - `Play plays the current chunk` — Play after Next → `backendResponse` called with `.../clip?start=<chunk 2 start>&end=<chunk 2 end>`.
  - `Save to library posts the chunk with the typed name` — type "Anna" in the "Speaker 2" row, Save to library → POST body `{labels:["Speaker 2"], start, end, name:"Anna"}`; toast "Saved to library as Anna"; the button reads "Saved".
  - `Save to library is disabled for an empty name, a short chunk, no audio and Others` — 4 cases; "Me" with a name is enabled.
  - `a failed save shows the error and keeps Save enabled`.
  - Keep the existing names/Undo test green.
- [ ] **Step 2:** Run `cd frontend && bun test --isolate ./tests/components/name-speakers-dialog.test.tsx`. Expected: FAIL.
- [ ] **Step 3:** Implement: per-row position state keyed by row key; saved set keyed by `${rowKey}@${start}`; one player for the dialog (playing a chunk stops the other); after a successful save set the row's labels to the saved name in `names` state. Texts: counter `chunk {i} / {n} · {h:mm:ss} · {seconds} s`; button `Save to library` / `Saved`; note under the rows `Saved chunks are uploaded to the transcription service as voice samples.`; dialog description `Listen to each speaker's lines, type a name, and save good lines to the speaker library.`
- [ ] **Step 4:** Run the test file and `bunx tsc --noEmit -p .` in `frontend/`. Expected: PASS, no type errors.
- [ ] **Step 5: Commit** `feat(speakers): chunk player and Save to library in Name Speakers`.

---

### Task 6: Settings → Speakers tab

**Files:**
- Create: `frontend/src/components/SpeakerLibrarySettings.tsx`
- Modify: `frontend/src/app/settings/page.tsx` (TABS entry `{ value: 'speakers', label: 'Speakers', icon: Users }` after Transcription, and its `TabsContent`)
- Test: `frontend/tests/components/speaker-library-settings.test.tsx`

**Interfaces:**
- Consumes: the Task 2 routes; `ConfirmationModal` (`frontend/src/components/ConfirmationModel/confirmation-modal.tsx`: `{onConfirm, onCancel, text, isOpen}`).
- Produces: `export function SpeakerLibrarySettings(): JSX.Element`.

- [ ] **Step 1: Write the failing tests** (mock `backendService` and `sonner` as the dialog test does):
  - `lists speakers and their samples` — "Anna · 2 samples", each sample row shows `9.2 s` and its added date.
  - `plays a sample` — Play → `backendResponse('/speaker-library/<id>/samples/<sid>/audio')`, `Audio.play` called with a `blob:` URL.
  - `renames a speaker` — Rename, type "Anna K", Save → PUT body `{name:"Anna K"}`, list reloads; an empty or 41-char name keeps Save disabled.
  - `deletes a speaker and removes a sample after confirmation` — DELETE paths called only after Confirm; Cancel sends nothing.
  - `error state shows the message and Retry loads again` — first GET rejects with `Error('The transcription service refused the API key. Check the API key in Settings.')` → that text and a Retry button; Retry → GET again.
  - `empty library shows the hint` — `Add speakers from a meeting: Name Speakers → Save to library.`
- [ ] **Step 2:** Run `bun test --isolate ./tests/components/speaker-library-settings.test.tsx`. Expected: FAIL (module not found).
- [ ] **Step 3:** Implement the component (load on mount; one player; confirmation texts `Delete {name} and all samples from the speaker library?` and `Remove this sample from {name}?`) and the tab.
- [ ] **Step 4:** Run the test file and `bunx tsc --noEmit -p .`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(settings): Speakers tab for the speaker library`.

---

### Task 7: Docs, full test run and app check

**Files:**
- Modify: `docs/architecture/model-interfaces.md` (2.3: the library routes the app now uses; 3.2/3.3: library matching and 16 kbit/s parts; remove the speaker routes from "Not used by the app"), `docs/architecture.md` ("Speakers" bullet: library, Save to library, Settings → Speakers)

- [ ] **Step 1:** Update the docs as listed.
- [ ] **Step 2:** Run `cd python-backend && uv run pytest -q` and `cd frontend && bun test --isolate ./tests` and `scripts/dead-code.sh`. Expected: all pass (write down any failure that exists on master too).
- [ ] **Step 3:** Dev app check with the verify-meetily skill (`launch`): open a meeting with speakers, step through chunks, Save 1 chunk as a new name, check Settings → Speakers lists it, play it, rename it, remove it. Re-transcribe a meeting with that voice and speakers on: the name shows. Record a short live meeting with that voice: the name shows. Delete every test speaker afterwards.
- [ ] **Step 4:** Local build check for playback (CSP): `cd frontend && npx pnpm@11.22.0 tauri build --debug --no-bundle`, start `target/debug/meetily-own`, play a chunk in Name Speakers and a sample in Settings → Speakers, quit with Cmd+Q.
- [ ] **Step 5: Commit** `docs: speaker library in model interfaces and architecture`.
