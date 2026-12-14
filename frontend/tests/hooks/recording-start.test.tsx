import { afterAll, afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
const paths = ['sonner', '../../src/contexts/TranscriptContext', '../../src/components/Sidebar/SidebarProvider',
  '../../src/contexts/ConfigContext', '../../src/contexts/RecordingStateContext', '../../src/services/recordingService',
  '../../src/lib/analytics', '../../src/lib/recordingNotification'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
const { RecordingStatus } = await import('../../src/contexts/RecordingStateContext');
const hadWindow = 'window' in globalThis;
const originalSessionStorage = globalThis.sessionStorage;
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

let status = RecordingStatus.IDLE;
const starts = mock(async (_mic: string | null, _system: string | null, _title: string) => {});
mock.module('sonner', () => ({ toast: { error: () => {} } }));
mock.module('../../src/contexts/TranscriptContext', () => ({ useTranscripts: () => ({ clearTranscripts: () => {}, setMeetingTitle: () => {} }) }));
mock.module('../../src/components/Sidebar/SidebarProvider', () => ({ useSidebar: () => ({ setIsMeetingActive: () => {} }) }));
mock.module('../../src/contexts/ConfigContext', () => ({ useConfig: () => ({ selectedDevices: null }) }));
mock.module('../../src/contexts/RecordingStateContext', () => ({ RecordingStatus, useRecordingState: () => ({ status, setStatus: () => {} }) }));
mock.module('../../src/services/recordingService', () => ({ recordingService: { startRecordingWithDevices: starts } }));
mock.module('../../src/lib/analytics', () => ({ default: { trackButtonClick: () => {} } }));
mock.module('../../src/lib/recordingNotification', () => ({ showRecordingNotification: async () => {} }));
const { useRecordingStart } = await import('../../src/hooks/useRecordingStart');

let renderer: ReactTestRenderer | undefined;
let isRecording = false;
function View() {
  useRecordingStart(isRecording, value => { isRecording = value; });
  return null;
}
const render = () => act(async () => { renderer = create(<View />); });
const rerender = () => act(async () => { renderer!.update(<View />); });
const requestDetectedStart = () => {
  sessionStorage.setItem('autoStartRecording', 'true');
  sessionStorage.setItem('autoStartMeetingTitle', 'Zoom call');
  sessionStorage.setItem('autoStartDetected', 'true');
};

beforeEach(() => { data.clear(); starts.mockClear(); status = RecordingStatus.IDLE; isRecording = false; });
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
});

test('a detected start requested during a save waits until the save is done', async () => {
  status = RecordingStatus.SAVING;
  requestDetectedStart();
  await render();
  expect(starts).not.toHaveBeenCalled();
  status = RecordingStatus.IDLE;
  await rerender();
  expect(starts.mock.calls.map(c => c[2])).toEqual(['Zoom call']);
});

test('a direct start drops an older pending auto-start request', async () => {
  status = RecordingStatus.SAVING;
  requestDetectedStart();
  await render();
  status = RecordingStatus.IDLE;
  isRecording = false;
  // The direct start runs first (same tick as the status change in the app).
  await act(async () => { window.dispatchEvent(new Event('start-recording-from-sidebar')); });
  expect(sessionStorage.getItem('autoStartRecording')).toBeNull();
  expect(sessionStorage.getItem('autoStartDetected')).toBeNull();
  expect(starts).toHaveBeenCalledTimes(1);
});
