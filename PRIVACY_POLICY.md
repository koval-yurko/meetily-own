# Meetily-Own Privacy Policy

*Last updated: 2026-12-13*

Meetily-Own is a macOS meeting recorder. It is a fork of the open-source Meetily app. The app runs no AI models on your Mac. It sends audio and text to 2 external services that you configure. This policy tells you what leaves your Mac, where it goes, and what stays on your Mac.

## What stays on your Mac

- **Recordings**: the app saves the mixed audio of each meeting to your recordings folder (default `~/Movies/meetily-own-recordings`).
- **Meetings, transcripts and summaries**: the app keeps them in a local SQLite database in its application data folder.
- **API keys**: the app keeps the STT and LLM API keys in the macOS Keychain. It does not write them to the database or to log files.

You can delete a meeting in the app. You can also delete the recordings folder and the application data folder at any time.

## What leaves your Mac

### Speech-to-text (STT) service

- **When**: during a live recording, and when you import an audio file or re-transcribe a meeting.
- **What**: the meeting audio. During a live recording, the app sends only the speech parts that its voice detection selects.
- **Where**: the STT gateway URL that you enter in Settings > Transcription. The service returns the transcript text.
- **Rules**: the privacy policy of the operator of that service applies.

### LLM service

- **When**: when you generate or regenerate a summary.
- **What**: the meeting transcript, your summary template and any custom prompt.
- **Where**: the OpenAI-compatible LLM endpoint that you enter in Settings > Summary. The service returns the summary text.
- **Rules**: the privacy policy of the operator of that service applies.

### Usage analytics (optional, off by default)

Analytics works only when both of these are true:

1. The build contains the PostHog project key of the Meetily-Own maintainer. Builds without this key do not show the analytics switch and send nothing.
2. You turn on **Usage Analytics** in Settings. Analytics is off until you do.

When analytics is on, the app sends usage events to the PostHog project of the Meetily-Own maintainer:

- A random user ID and session ID that the app makes on your Mac
- App version, platform, macOS version and CPU architecture
- Feature use, for example recording started or stopped, summary generated, settings changed
- Counts and durations, for example meeting duration and transcript word count
- Random meeting IDs, model provider and model names, and error messages

The app never sends meeting audio, transcript text, summary text, meeting titles, file names or participant names to analytics. You can turn analytics off at any time in Settings.

### App updates

The app checks [the GitHub releases of Meetily-Own](https://github.com/koval-yurko/meetily-own/releases) for updates. GitHub receives the request and your IP address.

### Seasonal icon

A build with a configured doodle URL may fetch seasonal icons from that URL. Builds without it make no such request.

## Changes to this policy

Changes to this policy appear in this file in the [Meetily-Own repository](https://github.com/koval-yurko/meetily-own) and in the release notes.

## Contact

For privacy questions, [create an issue](https://github.com/koval-yurko/meetily-own/issues).
