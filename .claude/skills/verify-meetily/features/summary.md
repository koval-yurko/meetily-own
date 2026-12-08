# Generate a summary

On a meeting's details page, a user generates an AI summary of the transcript with the selected provider. Without an API key, this works with the built-in offline model (downloaded in onboarding) or with Ollama on localhost.

## Sub-features

- `summary-generate`: the "Generate Summary" button (title "Generate AI Summary") starts a summary. Success shows the toast "Summary generated successfully!".
- `summary-stop`: "Stop summary generation" cancels a running summary.
- `summary-model`: "AI Model" (title "Summary Settings") opens the "Model Settings" dialog. The providers are "Built-in AI (Offline, No API needed)", Claude, Custom Server (OpenAI), Groq, Ollama, OpenAI and OpenRouter.
- `summary-regenerate`: after a summary exists, the title changes to "Regenerate AI Summary".

## How to get to it (user POV)

- Meeting details page → "Summary" region → "Generate Summary".
- Settings → "Summary" tab, for the default provider.

## Driving it with control-meetily

Preconditions:

- A meeting with a transcript ([meetings.md](./meetings.md)).
- An external LLM is configured (after Phase 3: the own OpenAI-compatible endpoint from `CLAUDE_OCP_URL` / `CLAUDE_OCP_KEY` in `.env`). The built-in model is not used on this project.

- **Open the meeting.** Follow `meetings-open`. Then run `$C tree "Summary"`.
- **Pick the provider.** Run `$C click AXButton "AI Model"` (if the text is hidden, use the title "Summary Settings"). Then run `$C wait-for "Model Settings"`, choose the configured external provider (after Phase 3 this list has no "Built-in AI"), save, and `$C shot summary-model`.
- **Generate.** Run `$C click AXButton "Generate Summary"`, then `$C wait-for "Summary generated successfully" 600` and `$C shot summary-done`.
- **Side effects.** `$C db "select status from summary_processes where meeting_id='<id>'"` is complete. The Summary region shows text that refers to the synthetic speech (for example "budget").

## Gotchas

- Not proven yet.
- The "Generate Summary" text is hidden when the panel is narrow (`@[24rem]`). Then only the title "Generate AI Summary" is in the AX tree.
- A cloud provider sends the transcript off the machine. Use only synthetic meetings, and use the built-in model or Ollama for verification.
- The built-in model takes time on CPU. Use a long `wait-for` timeout and check `$C logs` for progress instead of failing early.
