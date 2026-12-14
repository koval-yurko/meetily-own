import { expect, test } from 'bun:test';
import { takeAutoStartRequest } from '../../src/lib/auto-start';

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => void data.set(key, value),
    removeItem: key => void data.delete(key),
  } as Storage;
}

test('takeAutoStartRequest reads and clears the keys', () => {
  const s = memoryStorage();
  s.setItem('autoStartRecording', 'true');
  s.setItem('autoStartMeetingTitle', 'Zoom call');
  s.setItem('autoStartDetected', 'true');
  expect(takeAutoStartRequest(s)).toEqual({ title: 'Zoom call', detected: true });
  expect(s.getItem('autoStartRecording')).toBeNull();
  expect(s.getItem('autoStartMeetingTitle')).toBeNull();
  expect(takeAutoStartRequest(s)).toBeNull();
});

test('a tray start has no title and is not detected', () => {
  const s = memoryStorage();
  s.setItem('autoStartRecording', 'true');
  expect(takeAutoStartRequest(s)).toEqual({ title: null, detected: false });
});
