import type { Transcript } from '@/types';

/**
 * The name to show for each live line: the speaker library name of its voice, else the label ("Speaker N").
 * The service matches a voice after some speech, so the latest name of a label also names its earlier lines.
 */
export function liveSpeakerNames(transcripts: Transcript[]): (string | undefined)[] {
  const names = new Map<string, string>();
  for (const t of transcripts) {
    if (t.speaker && t.speaker_name) names.set(t.speaker, t.speaker_name);
  }
  return transcripts.map(t => (t.speaker ? names.get(t.speaker) ?? t.speaker : undefined));
}
