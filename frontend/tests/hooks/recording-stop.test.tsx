import { afterAll, afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { act, create } from 'react-test-renderer';
const paths = ['sonner', 'next/navigation', '@tauri-apps/api/core', '@tauri-apps/api/event',
  '../../src/hooks/meeting-details/useSummaryGeneration', '../../src/contexts/ConfigContext', '../../src/contexts/TranscriptContext',
  '../../src/components/Sidebar/SidebarProvider', '../../src/contexts/RecordingStateContext', '../../src/services/storageService',
  '../../src/services/transcriptService', '../../src/lib/analytics', '../../src/lib/summary-language-preferences'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
const { RecordingStatus } = await import('../../src/contexts/RecordingStateContext');
const hadWindow = 'window' in globalThis;
const originalSessionStorage = globalThis.sessionStorage;
const originalLocation = (globalThis as { location?: unknown }).location;
const originalSetTimeout = globalThis.setTimeout;
const originalConsoleError = console.error;
afterAll(() => {
  for (const [path, exports] of originals) mock.module(path, () => exports);
  if (!hadWindow) delete (globalThis as { window?: unknown }).window;
  globalThis.sessionStorage = originalSessionStorage;
});

const data = new Map<string, string>();
globalThis.sessionStorage = {
  getItem: (key: string) => data.get(key) ?? null,
  setItem: (key: string, value: string) => void data.set(key, value),
  removeItem: (key: string) => void data.delete(key),
} as Storage;
if (!hadWindow) (globalThis as { window?: unknown }).window = globalThis;

const invoke = mock(async (_cmd: string, _args?: unknown) => {});
const push = mock((_path: string) => {});
const setStatus = mock((_status: unknown, _message?: string) => {});
const clearTranscripts = mock(() => {});
let warningThrows = false;
let markSavedThrows = false;
const toast = {
  success: () => {}, error: () => {},
  warning: () => { if (warningThrows) { warningThrows = false; throw new Error('toast failed'); } },
};
mock.module('sonner', () => ({ toast }));
mock.module('next/navigation', () => ({ useRouter: () => ({ push }) }));
mock.module('@tauri-apps/api/core', () => ({ invoke }));
mock.module('@tauri-apps/api/event', () => ({ listen: async () => () => {} }));
mock.module('../../src/hooks/meeting-details/useSummaryGeneration', () => ({ requestAutoSummary: async () => {} }));
mock.module('../../src/contexts/ConfigContext', () => ({ useConfig: () => ({ isAutoSummary: false }) }));
mock.module('../../src/contexts/TranscriptContext', () => ({
  useTranscripts: () => ({
    transcriptsRef: { current: [] }, flushBuffer: () => {}, clearTranscripts, meetingTitle: 'Zoom call',
    markMeetingAsSaved: async () => { if (markSavedThrows) throw new Error('indexeddb failed'); },
  }),
}));
mock.module('../../src/components/Sidebar/SidebarProvider', () => ({
  useSidebar: () => ({ refetchMeetings: async () => {}, setCurrentMeeting: () => {}, setMeetings: () => {}, meetings: [], setIsMeetingActive: () => {} }),
}));
mock.module('../../src/contexts/RecordingStateContext', () => ({
  RecordingStatus, useRecordingState: () => ({ status: RecordingStatus.IDLE, setStatus }),
}));
mock.module('../../src/services/storageService', () => ({
  storageService: { saveMeeting: async () => ({ meeting_id: 'm1' }), getMeeting: async () => ({ title: 'Zoom call' }) },
}));
mock.module('../../src/services/transcriptService', () => ({
  transcriptService: { getTranscriptionStatus: async () => ({ is_processing: false, chunks_in_queue: 0, last_activity_ms: 0 }) },
}));
mock.module('../../src/lib/analytics', () => ({
  default: { trackButtonClick: () => {}, trackPageView: () => {}, getMeetingsCountToday: async () => 0,
    trackMeetingCompleted: async () => {}, updateMeetingCount: async () => {}, calculateDaysSince: async () => null, track: async () => {} },
}));
mock.module('../../src/lib/summary-language-preferences', () => ({
  applyPinnedSummaryLanguageToMeeting: async () => { throw new Error('no preference store'); },
  detectAndCacheSummaryLanguage: async () => {},
}));
const { useRecordingStop } = await import('../../src/hooks/useRecordingStop');

async function stopDetectedRecording() {
  let stop: ((callApi: boolean) => Promise<void>) | undefined;
  function View() {
    stop = useRecordingStop(() => {}, () => {}).handleRecordingStop;
    return null;
  }
  const renderer = await act(async () => create(<View />));
  data.set('detectedRecording', 'true');
  data.set('last_recording_folder_path', '/rec/zoom');
  await act(async () => { await stop!(true); });
  await act(async () => renderer.unmount());
}
const savedReports = () => invoke.mock.calls.filter(c => c[0] === 'detected_meeting_saved').map(c => c[1]);

// Both tests throw on purpose: the hook's console.error is expected, and silenced.
const consoleError = mock((..._args: unknown[]) => {});
beforeEach(() => {
  data.clear(); invoke.mockClear(); push.mockReset(); setStatus.mockClear(); clearTranscripts.mockClear(); consoleError.mockClear(); warningThrows = false; markSavedThrows = false;
  delete (globalThis as { __meetilySavesInProgress?: number }).__meetilySavesInProgress;
  (globalThis as { location?: unknown }).location = { pathname: '/settings' };
  // The stop waits seconds for late transcripts: run every timer at once.
  globalThis.setTimeout = ((fn: () => void) => { fn(); return 0; }) as unknown as typeof setTimeout;
  console.error = consoleError;
});
afterEach(() => {
  (globalThis as { location?: unknown }).location = originalLocation;
  globalThis.setTimeout = originalSetTimeout;
  console.error = originalConsoleError;
});

test('a step that fails after the save still reports the saved meeting to the end window', async () => {
  warningThrows = true;
  await stopDetectedRecording();
  expect(savedReports()).toEqual([{ meetingId: 'm1', folderPath: '/rec/zoom', title: 'Zoom call' }]);
  expect(consoleError).toHaveBeenCalled();
});

test('a start that waited for a save on another page opens `/` even when a step after the save failed', async () => {
  markSavedThrows = true;
  data.set('autoStartRecording', 'true');
  await stopDetectedRecording();
  expect(push.mock.calls).toEqual([['/']]);
  expect((globalThis as { __meetilySavesInProgress?: number }).__meetilySavesInProgress).toBe(0);
  expect(consoleError).toHaveBeenCalled();
});

test('the status resets and the transcript clears even when the post-save navigation throws', async () => {
  push.mockImplementation(() => { throw new Error('navigation failed'); });
  // Hold the 2 s post-save timer to run it the way the browser does: outside the stop.
  const postSave: (() => void)[] = [];
  globalThis.setTimeout = ((fn: () => void, ms?: number) => { if (ms === 2000) postSave.push(fn); else fn(); return 0; }) as unknown as typeof setTimeout;
  await stopDetectedRecording();
  expect(postSave).toHaveLength(1);
  setStatus.mockClear();
  clearTranscripts.mockClear();
  consoleError.mockClear();
  expect(() => postSave[0]()).not.toThrow();
  expect(clearTranscripts).toHaveBeenCalled();
  expect(setStatus.mock.calls.at(-1)).toEqual([RecordingStatus.IDLE]);
  expect(consoleError).toHaveBeenCalled();
  expect((globalThis as { __meetilySavesInProgress?: number }).__meetilySavesInProgress).toBe(0);
});
