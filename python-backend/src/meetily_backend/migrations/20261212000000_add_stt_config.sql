-- Migration: external STT settings (Phase 4)
-- Gateway URL, language and diarize as JSON; the API key is in the macOS keychain.
-- The local Whisper/Parakeet models and the old cloud STT providers are gone: clear their plain-text keys.

ALTER TABLE transcript_settings ADD COLUMN sttConfig TEXT;
UPDATE transcript_settings SET whisperApiKey = NULL, deepgramApiKey = NULL, elevenLabsApiKey = NULL, groqApiKey = NULL, openaiApiKey = NULL;
