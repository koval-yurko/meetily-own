-- Names that the user gave to the speaker labels of a meeting, as a JSON object {"Speaker 1": "Anna"}.
ALTER TABLE meetings ADD COLUMN speaker_names TEXT;
