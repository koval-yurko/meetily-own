# Generate a summary

On a meeting's details page, a user generates an AI summary of the transcript. Since Phase 3 the Python sidecar makes it: it calls 1 OpenAI-compatible LLM (base URL, API key in the macOS keychain, model) and sends progress to the screen through Server-Sent Events (`GET /summaries/<meeting>/events`). There is no built-in model and no Ollama.

## Sub-features

- `summary-llm-settings`: Settings → "Summary" tab → "Summary Model Configuration": "Base URL", "API key", "Model" (list from `GET <base>/models`, "Refresh the model list"), "Advanced", "Test connection", "Save". The same form is onboarding step 3 ("Connect your summary LLM").
- `summary-generate`: the "Generate Summary" button starts a summary. Success shows "Summary completed" and the toast "Summary generated successfully!". The summary title renames the meeting.
- `summary-error`: a failure (wrong key, no network) shows "Error generating summary" and a toast with the reason. The transcript does not change; a previous summary is restored.
- `summary-stop`: "Stop summary generation" cancels a running summary.
- `summary-regenerate`: after a summary exists, the button is "Regenerate Summary".

## How to get to it (user POV)

- Meeting details page → "Summary" region → "Generate Summary".
- Settings → "Summary" tab, for the LLM settings.

## Driving it with control-meetily

Proven 2026-12-11 on the dev build (Phase 3) with the fake LLM server, window at 314,129.

Preconditions:

- A meeting with transcript rows. Import Audio makes one from synthetic speech: `say -o /tmp/x.aiff "..."`, convert to 16 kHz WAV with `target/debug/ffmpeg`, then `$C click AXButton "Import Audio"`, `$C click AXButton "Select Audio File"`, and in the macOS dialog press Cmd+Shift+G, type the path, Return, Return; then `$C click AXButton "Import"` and `$C wait-for "No Summary Generated Yet" 180`. Import needs the Parakeet model (until Phase 4).
- An LLM: either the fake server (`cd python-backend && uv run python -c "import sys,uvicorn; sys.path.insert(0,'tests'); from fakes.fake_llm_server import make_app; uvicorn.run(make_app(), port=18999)"`, key `good-key`, model `fake-model`), or the own endpoint from `CLAUDE_OCP_*` in the repository `.env` (the dev placeholder loads it, and it overrides Settings; the form then shows "Development environment variables override these settings").

- **Settings.** `$C click AXButton "Settings"`, `$C click AXRadioButton "Summary"`. `$C set AXTextField "Base URL" "<url>"` and `$C set AXTextField "Model" "<model>"` work. The API key is a password field: `set` does not reach React, so click into it (`$C click-at` on the field from `tree`) and `$C type "<key>"`. `$C click AXButton "Test connection"`, `$C wait-for "Connected"`, `$C click AXButton "Save"`, `$C wait-for "saved"`. Check: `$C db "select provider, model, customOpenAIConfig from settings"` has no key; `security find-generic-password -s work.kovalchuk.yurii.meetily-own-preview -a llm-api-key` finds the item (never print it with `-w`).
- **Generate.** Open the meeting, `$C click AXButton "Generate Summary"`, then `$C wait-for "Summary completed" 120` and `$C shot summary-done`. `$C db "select status from summary_processes where meeting_id='<id>'"` is `completed`.
- **Error.** Stop the fake server (or save a wrong key), `$C click AXButton "Regenerate Summary"`, `$C wait-for "not reachable" 90` (wrong key: "API key"). Compare `select id, transcript from transcripts where meeting_id='<id>'` before and after: same rows. `summary_processes.result` is the previous summary again.

## Gotchas

- Do not chain `tree` right after "Generate Summary" in 1 shell command: an AX call during the first SSE events hung once for 2 minutes. Use `wait-for`.
- The own endpoint gets the transcript. Use only synthetic meetings.
- A "no network" failure takes about 7 s per LLM call (3 retries: 1, 2 and 4 s).
- `$C db` falls back to a `query_only` connection while the app holds the WAL files.
