import { afterAll, afterEach, beforeEach, describe, expect, mock, test } from 'bun:test';
import { useEffect } from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { SummaryProcessResponse } from '../../src/types';

const originalCore = { ...await import('@tauri-apps/api/core') };
const originalAnalytics = { ...await import('../../src/lib/analytics') };
const originalPreferences = { ...await import('../../src/lib/summary-language-preferences') };
const originalToast = { ...await import('sonner') };
const originalNavigation = { ...await import('next/navigation') };
const originalConfig = { ...await import('../../src/contexts/ConfigContext') };
const originalBackend = { ...await import('../../src/services/backendService') };
afterAll(() => {
  mock.module('@tauri-apps/api/core', () => originalCore);
  mock.module('../../src/lib/analytics', () => originalAnalytics);
  mock.module('../../src/lib/summary-language-preferences', () => originalPreferences);
  mock.module('sonner', () => originalToast);
  mock.module('next/navigation', () => originalNavigation);
  mock.module('../../src/contexts/ConfigContext', () => originalConfig);
  mock.module('../../src/services/backendService', () => originalBackend);
});

let selectedMeeting = 'meeting-a';
mock.module('next/navigation', () => ({
  usePathname: () => '/meeting-details', useRouter: () => ({}),
  useSearchParams: () => new URLSearchParams({ id: selectedMeeting }),
}));
mock.module('../../src/contexts/RecordingStateContext', () => ({ useRecordingState: () => ({ isRecording: false }) }));
mock.module('../../src/contexts/ConfigContext', () => ({ useConfig: () => ({ isAutoSummary: false }) }));
const notify = mock(() => {});
mock.module('sonner', () => ({ toast: { info: notify, error: notify, success: notify, warning: notify } }));
mock.module('../../src/lib/analytics', () => ({ default: {
  trackPageView() {}, trackBackendConnection() {}, trackSummaryGenerationStarted: async () => {},
  trackSummaryGenerationCompleted: async () => {},
} }));
mock.module('../../src/lib/summary-language-preferences', () => ({
  readCachedDetectedSummaryLanguage: async () => null,
  detectAndCacheSummaryLanguage: async () => ({ language: 'en' }),
  readMeetingSummaryLanguage: async () => ({ language: 'en', storage: 'metadata' }),
}));
const metadata = (id: string) => ({ id, title: id, created_at: '2026-09-01', updated_at: '2026-09-01' });
let readMetadata: (id: string) => Promise<unknown>;
let readTranscripts: (id: string) => Promise<unknown>;
const transcriptPage = {
  transcripts: [{ id: 'transcript', text: 'Meeting transcript', timestamp: '00:00' }], total_count: 1, has_more: false,
};
let savedSummary: SummaryProcessResponse;
const invoke = mock(async (command: string): Promise<unknown> => {
  if (command === 'doodle_sync') return null;
  throw new Error(`Unexpected command: ${command}`);
});
mock.module('@tauri-apps/api/core', () => ({ ...originalCore, invoke }));
const backendFetch = mock(async (path: string, _init?: RequestInit): Promise<unknown> => {
  if (path === '/meetings') return [];
  if (path === '/summaries') return { process_id: 'attempt-b' };
  if (/^\/summaries\/[^/]+\/cancel$/.test(path)) return { cancelled: true };
  const summary = path.match(/^\/summaries\/([^/]+)$/);
  if (summary) return { ...savedSummary, meeting_id: decodeURIComponent(summary[1]) };
  const meeting = path.match(/^\/meetings\/([^/]+)\/(metadata|transcripts)/);
  if (meeting?.[2] === 'metadata') return readMetadata(decodeURIComponent(meeting[1]));
  if (meeting?.[2] === 'transcripts') return readTranscripts(decodeURIComponent(meeting[1]));
  throw new Error(`Unexpected path: ${path}`);
});
// A controllable summary event stream in place of the Server-Sent Events of the sidecar.
let streams: { onData: (data: unknown) => Promise<void>; signal: AbortSignal }[] = [];
const backendEvents = mock((_path: string, onData: (data: unknown) => void | Promise<void>, signal: AbortSignal) =>
  new Promise<void>((_resolve, reject) => {
    streams.push({ signal, onData: async data => { try { await onData(data); } catch (error) { reject(error); } } });
    signal.addEventListener('abort', () => reject(new Error('aborted')));
  }));
mock.module('../../src/services/backendService', () => ({ ...originalBackend, backendFetch, backendEvents }));
const openStreams = () => streams.filter(stream => !stream.signal.aborted);

const { SidebarProvider } = await import('../../src/components/Sidebar/SidebarProvider');
const { useSummaryGeneration } = await import('../../src/hooks/meeting-details/useSummaryGeneration');
const { useMeetingData } = await import('../../src/hooks/meeting-details/useMeetingData');

// Use a lightweight content view around the actual route, transcript loader, state hooks and summary stream provider.
let summaryState: ReturnType<typeof useSummaryGeneration>;
let refresh: () => Promise<void>;
let mounts = 0;
function SummaryView(props: any) {
  const data = useMeetingData(props);
  summaryState = useSummaryGeneration({
    meeting: props.meeting, initialSummary: props.initialSummary, transcripts: data.transcripts,
    modelConfig: { provider: 'custom-openai', model: 'test' }, isModelConfigLoading: false,
    selectedTemplate: 'daily_standup', setAiSummary: data.setAiSummary, updateMeetingTitle: data.updateMeetingTitle,
  });
  refresh = props.onRefetchTranscripts;
  useEffect(() => { mounts += 1; }, []);
  return <output>{props.meeting.id}:{summaryState.summaryStatus}:{JSON.stringify(data.aiSummary)}</output>;
}
mock.module('../../src/app/meeting-details/page-content', () => ({ default: SummaryView }));
const { default: MeetingDetails } = await import('../../src/app/meeting-details/page');

let renderer: ReactTestRenderer | undefined;
const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');
beforeEach(() => {
  Object.defineProperty(globalThis, 'document', {
    configurable: true,
    value: Object.assign(new EventTarget(), { visibilityState: 'visible' }),
  });
  selectedMeeting = 'meeting-a';
  readMetadata = async id => metadata(id);
  readTranscripts = async () => transcriptPage;
  savedSummary = { meeting_id: selectedMeeting, status: 'pending', start: 'attempt-a', end: null, data: null, error: null, meetingName: 'Meeting A' };
  mounts = 0; streams = []; invoke.mockClear(); backendFetch.mockClear(); notify.mockClear();
});
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
  if (originalDocument) Object.defineProperty(globalThis, 'document', originalDocument);
  else Reflect.deleteProperty(globalThis, 'document');
});
async function show() {
  await act(async () => {
    const view = <SidebarProvider><MeetingDetails /></SidebarProvider>;
    if (renderer) renderer.update(view); else renderer = create(view);
  });
}
const text = () => JSON.stringify(renderer!.toJSON());
async function complete(text: string, attempt: string) {
  savedSummary = { ...savedSummary, status: 'completed', start: attempt, data: { markdown: text } };
  await act(async () => { for (const stream of openStreams()) await stream.onData(savedSummary); });
}
function deferMetadata() {
  let resolve!: (value: unknown) => void;
  readMetadata = () => new Promise(done => { resolve = done; });
  return async () => { await act(async () => { resolve(metadata(selectedMeeting)); }); };
}

describe('meeting route transcript refresh', () => {
  test('navigation waits for the new meeting first transcript page before mounting its view', async () => {
    await show();
    await complete('Summary A', 'attempt-a');
    selectedMeeting = 'meeting-b';
    savedSummary = { ...savedSummary, meeting_id: selectedMeeting, status: 'idle', data: null, start: null };
    let resolvePage!: (value: unknown) => void;
    readTranscripts = () => new Promise(resolve => { resolvePage = resolve; });
    await show();
    expect(renderer!.root.findAllByType('output')).toHaveLength(0);
    expect(mounts).toBe(1);
    await act(async () => { resolvePage(transcriptPage); });
    expect(text()).toContain('meeting-b');
    expect(summaryState.summaryStatus).toBe('idle');
    expect(text()).not.toContain('Summary A');
    expect(mounts).toBe(2);
  });

  test('completed regeneration survives refresh without reviving the original pending attempt', async () => {
    await show();
    await complete('Summary A', 'attempt-a');
    await act(async () => { await summaryState.handleRegenerateSummary(); });
    await complete('Summary B', 'attempt-b');
    expect(text()).toContain('Summary B');
    const finishRefresh = deferMetadata();
    await act(async () => { void refresh(); });
    expect(text()).toContain('Summary B');
    expect(openStreams()).toHaveLength(0);
    expect(mounts).toBe(1);
    await finishRefresh();
    expect(summaryState.summaryStatus).toBe('completed');
    expect(text()).toContain('Summary B');
    expect(openStreams()).toHaveLength(0);
    expect(mounts).toBe(1);
  });

  test('refresh during regeneration keeps the current attempt and its Stop token', async () => {
    await show();
    await complete('Summary A', 'attempt-a');
    await act(async () => { await summaryState.handleRegenerateSummary(); });
    const currentStream = openStreams()[0];
    const finishRefresh = deferMetadata();
    await act(async () => { void refresh(); });
    expect(openStreams()).toEqual([currentStream]);
    expect(summaryState.summaryStatus).toBe('regenerating');
    await finishRefresh();
    expect(openStreams()).toEqual([currentStream]);
    expect(summaryState.summaryStatus).toBe('regenerating');
    await act(async () => { await summaryState.handleStopGeneration(); });
    const cancel = backendFetch.mock.calls.find(([path]) => path === '/summaries/meeting-a/cancel');
    expect(JSON.parse(String(cancel?.[1]?.body))).toEqual({ process_id: 'attempt-b' });
    expect(openStreams()).toHaveLength(0);
  });
});
