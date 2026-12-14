import { afterAll, expect, mock, test } from 'bun:test';
const originals = await Promise.all(['@tauri-apps/plugin-notification'].map(async path =>
  [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });
const sendNotification = mock((_options: { title: string; body: string }) => {});
mock.module('@tauri-apps/plugin-notification', () => ({ sendNotification }));
const { afterRecordingSaved, canAutoStart, markDetectedRecording, reportAutoStartFailure, takeAutoStartRequest, takeDetectedRecording } =
  await import('../../src/lib/auto-start');
const { RecordingStatus } = await import('../../src/contexts/RecordingStateContext');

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

test('detected mark is read once', () => {
  const s = memoryStorage();
  markDetectedRecording(s, true);
  expect(takeDetectedRecording(s)).toBe(true);
  expect(takeDetectedRecording(s)).toBe(false);
});

test('a non-detected start clears an old mark', () => {
  const s = memoryStorage();
  markDetectedRecording(s, true);
  markDetectedRecording(s, false);
  expect(takeDetectedRecording(s)).toBe(false);
});

test('an auto-start waits while the previous recording is still stopping or saving', () => {
  for (const status of [RecordingStatus.STOPPING, RecordingStatus.PROCESSING_TRANSCRIPTS, RecordingStatus.SAVING, RecordingStatus.COMPLETED]) {
    expect(canAutoStart(status, false, false)).toBe(false);
  }
  expect(canAutoStart(RecordingStatus.IDLE, false, false)).toBe(true);
  expect(canAutoStart(RecordingStatus.ERROR, false, false)).toBe(true);
  expect(canAutoStart(RecordingStatus.IDLE, true, false)).toBe(false);
  expect(canAutoStart(RecordingStatus.IDLE, false, true)).toBe(false);
});

test('a failed detected start shows a system notification, not an alert', async () => {
  const alert = mock((_message?: string) => {});
  const originalAlert = globalThis.alert;
  globalThis.alert = alert;
  try {
    await reportAutoStartFailure(true, 'no mic');
    expect(sendNotification).toHaveBeenCalledWith({ title: 'Meetily-Own', body: 'Meetily could not start recording the call.' });
    expect(alert).not.toHaveBeenCalled();

    sendNotification.mockClear();
    await reportAutoStartFailure(false, 'no mic');
    expect(alert).toHaveBeenCalledWith('Failed to start recording.\n\nno mic');
    expect(sendNotification).not.toHaveBeenCalled();
  } finally {
    globalThis.alert = originalAlert;
  }
});

test('after a save the meeting opens, or with a start pending the auto-summary is requested here', () => {
  for (const [pending, autoSummary, expected] of [
    [false, true, ['open']],
    [true, true, ['summary']],
    [true, false, []],
  ] as const) {
    const s = memoryStorage();
    if (pending) s.setItem('autoStartRecording', 'true');
    const done: string[] = [];
    afterRecordingSaved(s, autoSummary, () => done.push('open'), () => done.push('summary'));
    expect(done).toEqual([...expected]);
  }
});
