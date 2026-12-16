import { expect, test } from 'bun:test';
import { liveSpeakerNames } from '../../src/lib/live-speakers';

const line = (speaker?: string, speaker_name?: string) => ({ id: 'x', text: 't', timestamp: '', speaker, speaker_name });

test('a library name found later names the earlier lines of that voice; others keep their label', () => {
  expect(liveSpeakerNames([
    line('Speaker 1'), line('Speaker 2'), line('Speaker 2', 'Anna'), line(), line('Speaker 1'),
  ])).toEqual(['Speaker 1', 'Anna', 'Anna', undefined, 'Speaker 1']);
});
