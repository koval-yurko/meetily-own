import { afterAll, afterEach, beforeEach, describe, expect, mock, test } from 'bun:test';
import { useEffect, useState } from 'react';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import { parseSummaryContent } from '../../src/lib/summary-content';
import type { MeetingSummary, SummaryProcessResponse } from '../../src/types';

// Bun shares module mocks between test files; restore application modules after this suite.
const originalAnalytics = { ...await import('../../src/lib/analytics') };
const originalPreferences = { ...await import('../../src/lib/summary-language-preferences') };
const originalToast = { ...await import('sonner') };
const originalBackend = { ...await import('../../src/services/backendService') };
afterAll(() => {
  mock.module('../../src/services/backendService', () => originalBackend);
  mock.module('../../src/lib/analytics', () => originalAnalytics);
  mock.module('../../src/lib/summary-language-preferences', () => originalPreferences);
  mock.module('sonner', () => originalToast);
});

mock.module('next/navigation', () => ({ usePathname: () => '/meeting-details', useRouter: () => ({}) }));
mock.module('../../src/contexts/RecordingStateContext', () => ({ useRecordingState: () => ({ isRecording: false }) }));
const notify = mock(() => {});
mock.module('sonner', () => ({ toast: { info: notify, error: notify, success: notify, warning: notify } }));
const trackCompletion = mock(async (..._args: Parameters<typeof originalAnalytics.default.trackSummaryGenerationCompleted>) => {});
mock.module('../../src/lib/analytics', () => ({ default: {
  trackBackendConnection() {}, trackSummaryGenerationStarted: async () => {}, trackCustomPromptUsed: async () => {},
  trackSummaryGenerationCompleted: trackCompletion,
} }));
let startProcess: () => Promise<{ process_id: string }>;
let getSummary: (meetingId: string) => Promise<SummaryProcessResponse>;
const invoke = mock(async (command: string): Promise<unknown> => {
  if (command === 'doodle_sync') return null;
  throw new Error(`Unexpected command: ${command}`);
});
mock.module('@tauri-apps/api/core', () => ({ invoke }));
const backendFetch = mock(async (path: string, _init?: RequestInit): Promise<unknown> => {
  if (path === '/meetings') return [];
  if (/^\/meetings\/[^/]+\/transcripts/.test(path)) return { transcripts: [{ text: 'Meeting transcript', timestamp: '00:00', speaker: 'Me', speaker_name: 'Anna' }], total_count: 1 };
  if (path === '/summaries') return startProcess();
  if (/^\/summaries\/[^/]+\/cancel$/.test(path)) return { cancelled: true };
  const summary = path.match(/^\/summaries\/([^/]+)$/);
  if (summary) return getSummary(decodeURIComponent(summary[1]));
  throw new Error(`Unexpected path: ${path}`);
});
// A controllable summary event stream in place of the Server-Sent Events of the sidecar.
interface Stream { path: string; onData: (data: unknown) => void | Promise<void>; signal: AbortSignal; fail: (error: Error) => void }
let streams: Stream[] = [];
const backendEvents = mock((path: string, onData: Stream['onData'], signal: AbortSignal) => new Promise<void>((_resolve, reject) => {
  const fail = (error: unknown) => reject(error);
  // Like backendEvents, a callback error ends the stream with that error.
  streams.push({ path, signal, fail, onData: async data => { try { await onData(data); } catch (error) { fail(error); } } });
  signal.addEventListener('abort', () => reject(new Error('aborted')));
}));
mock.module('../../src/services/backendService', () => ({ ...originalBackend, backendFetch, backendEvents }));
const openStreams = () => streams.filter(stream => !stream.signal.aborted);
async function emit(data: SummaryProcessResponse) {
  await act(async () => { for (const stream of openStreams()) await stream.onData(data); });
}
mock.module('../../src/lib/summary-language-preferences', () => ({
  readCachedDetectedSummaryLanguage: async () => null,
  detectAndCacheSummaryLanguage: async () => ({ language: 'en' }),
  readMeetingSummaryLanguage: async () => ({ language: 'en', storage: 'metadata' }),
}));
const { SidebarProvider, useSidebar } = await import('../../src/components/Sidebar/SidebarProvider');
const { useSummaryGeneration } = await import('../../src/hooks/meeting-details/useSummaryGeneration');

const response = (overrides: Partial<SummaryProcessResponse> = {}): SummaryProcessResponse => ({
  meeting_id: 'meeting-a', status: 'pending', start: 'attempt-a', end: null,
  data: null, error: null, meetingName: 'Meeting A', ...overrides,
});
let configuredModel = 'test';
let state: ReturnType<typeof useSummaryGeneration>;
function Status({ initialSummary, meetingId = 'meeting-a' }: {
  initialSummary: SummaryProcessResponse; meetingId?: string;
}) {
  const [summary, setAiSummary] = useState<MeetingSummary | null>(() => parseSummaryContent(initialSummary.data));
  const [title, updateMeetingTitle] = useState('Original title');
  state = useSummaryGeneration({
    meeting: { id: meetingId, created_at: '2026-09-01T00:00:00Z' },
    transcripts: [], modelConfig: { provider: 'custom-openai', model: configuredModel },
    isModelConfigLoading: false, selectedTemplate: 'daily_standup',
    setAiSummary, updateMeetingTitle, initialSummary,
  });
  return <output>{state.summaryStatus}:{state.summaryError}:{title}:{JSON.stringify(summary)}</output>;
}

let renderer: ReactTestRenderer;
const originalDocument = Object.getOwnPropertyDescriptor(globalThis, 'document');
beforeEach(() => {
  Object.defineProperty(globalThis, 'document', {
    configurable: true,
    value: Object.assign(new EventTarget(), { visibilityState: 'visible' }),
  });
  renderer = undefined as unknown as ReactTestRenderer;
  configuredModel = 'test';
  streams = [];
  notify.mockClear(); trackCompletion.mockClear(); invoke.mockClear(); backendFetch.mockClear();
  getSummary = async () => response();
  startProcess = async () => ({ process_id: 'attempt-a' });
});
afterEach(async () => {
  if (renderer) await act(async () => renderer.unmount());
  if (originalDocument) Object.defineProperty(globalThis, 'document', originalDocument);
  else Reflect.deleteProperty(globalThis, 'document');
});
async function show(initialSummary: SummaryProcessResponse | null, meetingId = 'meeting-a') {
  await act(async () => {
    const view = <SidebarProvider>{initialSummary && <Status key={meetingId} initialSummary={initialSummary} meetingId={meetingId} />}</SidebarProvider>;
    if (renderer) renderer.update(view); else renderer = create(view);
  });
}
const text = () => JSON.stringify(renderer.toJSON());
const cancelCalls = () => backendFetch.mock.calls.filter(([path]) => path.endsWith('/cancel'));

describe('summary state restored when returning to a meeting', () => {
  test('a stream error ends regeneration with an error and keeps the visible notes', async () => {
    await show(response({ data: { markdown: 'Previous summary' } }));
    expect(openStreams().map(stream => stream.path)).toEqual(['/summaries/meeting-a/events']);
    await act(async () => openStreams()[0].fail(new Error('Database unavailable')));
    expect(state.summaryStatus).toBe('error');
    expect(state.summaryError).toContain('Database unavailable');
    expect(text()).toContain('Previous summary');
    expect(openStreams()).toHaveLength(0);
  });

  test('failed cancellation recovery ends loading without discarding visible notes', async () => {
    await show(response({ data: { markdown: 'Previous summary' } }));
    getSummary = async () => { throw new Error('Database unavailable'); };
    await emit(response({ status: 'cancelled' }));
    expect(state.summaryStatus).toBe('error');
    expect(text()).toContain('Previous summary');
    expect(openStreams()).toHaveLength(0);
  });

  test.each(['stream', 'callback'])('the stream closes when the %s fails and its error callback also rejects', async (failure) => {
    function RejectingConsumer() {
      const { startSummaryPolling } = useSidebar();
      useEffect(() => {
        startSummaryPolling('meeting-a', 'attempt-a', async () => {
          throw new Error('Consumer failed');
        });
      }, [startSummaryPolling]);
      return null;
    }
    await act(async () => {
      renderer = create(<SidebarProvider><RejectingConsumer /></SidebarProvider>);
    });
    if (failure === 'stream') await act(async () => openStreams()[0].fail(new Error('Database unavailable')));
    else await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(openStreams()).toHaveLength(0);
  });

  test('a stream that ends without a final status reports an error', async () => {
    const updates: SummaryProcessResponse[] = [];
    backendEvents.mockImplementationOnce(async () => {});
    function Consumer() {
      const { startSummaryPolling } = useSidebar();
      useEffect(() => startSummaryPolling('meeting-a', 'attempt-a', result => { updates.push(result); }), [startSummaryPolling]);
      return null;
    }
    await act(async () => { renderer = create(<SidebarProvider><Consumer /></SidebarProvider>); });
    expect(updates.map(update => update.status)).toEqual(['error']);
  });

  test('resumes pending generation after leaving and returning, then displays completion', async () => {
    await show(response());
    expect(text()).toContain('processing');
    await show(null);
    expect(openStreams()).toHaveLength(0);
    await show(response());
    expect(text()).toContain('processing');
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' }, meetingName: 'New title' }));
    expect(text()).toContain('completed');
    expect(text()).toContain('Finished summary');
    expect(text()).toContain('New title');
    expect(openStreams()).toHaveLength(0);
  });

  test('progress events show their message while the job runs', async () => {
    await show(response());
    await emit(response({ progress: { stage: 'chunk', current: 2, total: 5, message: 'Summarizing part 2 of 5' } }));
    expect(state.summaryStatus).toBe('processing');
    expect(state.summaryProgress?.message).toBe('Summarizing part 2 of 5');
    expect(state.getSummaryStatusMessage('processing')).toBe('Summarizing part 2 of 5');
    expect(openStreams()).toHaveLength(1);
  });

  test('keeps regeneration loading with old content and restores content on failure', async () => {
    await show(response({ data: { markdown: 'Previous summary' } }));
    expect(text()).toContain('processing');
    getSummary = async () => response({ status: 'failed', error: 'Model unavailable', data: { markdown: 'Previous summary' } });
    await emit(response({ status: 'failed', error: 'Model unavailable' }));
    expect(text()).toContain('completed');
    expect(text()).toContain('Previous summary');
  });

  test('shows a failure that happened while the meeting was closed', async () => {
    await show(response({ status: 'failed', error: 'Model unavailable' }));
    expect(text()).toContain('error');
    expect(text()).toContain('Model unavailable');
    expect(openStreams()).toHaveLength(0);
  });

  test('keeps restored notes and exposes a regeneration failure that happened while away', async () => {
    await show(response({ status: 'failed', error: 'Model unavailable', data: { markdown: 'Previous summary' } }));
    expect(state.summaryStatus).toBe('error');
    expect(text()).toContain('Model unavailable');
    expect(text()).toContain('Previous summary');
    expect(notify).not.toHaveBeenCalled();
  });

  test('ordinary rerenders keep the existing stream attached', async () => {
    const initial = response();
    await show(initial);
    const [stream] = openStreams();
    await show(initial);
    expect(openStreams()).toEqual([stream]);
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(state.summaryStatus).toBe('completed');
  });

  test('hydrates completed and cancelled records without replaying notifications or analytics', async () => {
    await show(response({ status: 'completed', data: { markdown: 'Finished while away' } }));
    expect(state.summaryStatus).toBe('completed');
    expect(text()).toContain('Finished while away');
    await show(null);
    await show(response({ status: 'cancelled', data: { markdown: 'Restored summary' } }));
    expect(state.summaryStatus).toBe('completed');
    expect(text()).toContain('Restored summary');
    expect(openStreams()).toHaveLength(0);
    expect(notify).not.toHaveBeenCalled();
    expect(trackCompletion).not.toHaveBeenCalled();
  });

  test('ignores a response belonging to another meeting', async () => {
    await show(response({ meeting_id: 'meeting-b' }));
    expect(state.summaryStatus).toBe('idle');
    expect(openStreams()).toHaveLength(0);
  });

  test('Stop uses the restored process token', async () => {
    await show(response());
    await act(async () => state.handleStopGeneration());
    const [path, init] = cancelCalls()[0];
    expect(path).toBe('/summaries/meeting-a/cancel');
    expect(JSON.parse(String(init!.body))).toEqual({ process_id: 'attempt-a' });
    expect(state.summaryStatus).toBe('idle');
    expect(openStreams()).toHaveLength(0);
  });

  test('a late completion from meeting A cannot change meeting B', async () => {
    await show(response());
    const [streamA] = openStreams();
    await show(response({ meeting_id: 'meeting-b', status: 'idle', start: null }), 'meeting-b');
    await act(async () => streamA.onData(response({ status: 'completed', data: { markdown: 'Wrong meeting' } })));
    expect(state.summaryStatus).toBe('idle');
    expect(text()).not.toContain('Wrong meeting');
    expect(notify).not.toHaveBeenCalled();
  });

  test('leaving before the start response arrives keeps the backend job running for a later visit', async () => {
    let resolve!: (value: { process_id: string }) => void;
    startProcess = () => new Promise(done => { resolve = done; });
    await show(response({ status: 'idle', start: null }));
    let generation!: Promise<void>;
    await act(async () => { generation = state.handleGenerateSummary(); });
    await show(null);
    await act(async () => { resolve({ process_id: 'attempt-a' }); await generation; });
    expect(cancelCalls()).toEqual([]);
    expect(openStreams()).toHaveLength(0);
    await show(response());
    expect(state.summaryStatus).toBe('processing');
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(state.summaryStatus).toBe('completed');
  });

  test('a new generation posts the transcript and shows the completed summary', async () => {
    await show(response({ status: 'idle', start: null }));
    await act(async () => state.handleGenerateSummary('Focus on risks'));
    const [, init] = backendFetch.mock.calls.find(([path]) => path === '/summaries')!;
    expect(JSON.parse(String(init!.body))).toEqual({
      meeting_id: 'meeting-a', text: '00:00 Anna: Meeting transcript', template_id: 'daily_standup',
      custom_prompt: 'Focus on risks', summary_language: 'en',
    });
    expect(state.summaryStatus).toBe('processing');
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(state.summaryStatus).toBe('completed');
    expect(text()).toContain('Finished summary');
  });

  test('a failed new generation shows the error', async () => {
    await show(response({ status: 'idle', start: null }));
    await act(async () => state.handleGenerateSummary());
    await emit(response({ status: 'failed', error: 'The API key was rejected.' }));
    expect(state.summaryStatus).toBe('error');
    expect(state.summaryError).toBe('The API key was rejected.');
    expect(notify).toHaveBeenCalledWith('Failed to generate summary', { description: 'The API key was rejected.' });
    expect(openStreams()).toHaveLength(0);
  });

  test('a failed regeneration from the toolbar restores the previous summary instead of an error', async () => {
    await show(response({ status: 'completed', data: { markdown: 'Previous summary' } }));
    await act(async () => state.handleGenerateSummary('', true));
    expect(state.summaryStatus).toBe('regenerating');
    getSummary = async () => response({ status: 'failed', error: 'LLM down', data: { markdown: 'Previous summary' } });
    await emit(response({ status: 'failed', error: 'LLM down' }));
    expect(state.summaryStatus).toBe('completed');
    expect(state.summaryError).toBeNull();
    expect(text()).toContain('Previous summary');
    expect(notify).toHaveBeenCalledWith('Failed to regenerate summary', { description: 'LLM down. Your previous summary has been restored.' });
  });

  test('a cancelled generation restores the saved summary', async () => {
    await show(response({ data: { markdown: 'Previous summary' } }));
    getSummary = async () => response({ status: 'cancelled', data: { markdown: 'Previous summary' } });
    await emit(response({ status: 'cancelled' }));
    expect(state.summaryStatus).toBe('completed');
    expect(text()).toContain('Previous summary');
    expect(openStreams()).toHaveLength(0);
  });

  test('generation without a configured model opens the settings', async () => {
    configuredModel = '';
    await show(response({ status: 'idle', start: null }));
    await act(async () => state.handleGenerateSummary());
    expect(state.summaryStatus).toBe('error');
    expect(backendFetch.mock.calls.some(([path]) => path === '/summaries')).toBe(false);
  });

  test('completion analytics retain the model used to start the attempt after settings change', async () => {
    const initial = response({ status: 'idle', start: null });
    await show(initial);
    await act(async () => state.handleGenerateSummary());
    configuredModel = 'different-model';
    await show(initial);
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(trackCompletion.mock.calls[0]?.slice(0, 3)).toEqual(['custom-openai', 'test', true]);
  });

  test('an old stream cannot stop a resumed stream for the same process', async () => {
    await show(response());
    const [oldStream] = openStreams();
    await show(null);
    await show(response());
    await act(async () => oldStream.onData(response({ status: 'completed', data: { markdown: 'Finished summary' } })));
    expect(openStreams()).toHaveLength(1);
    await emit(response({ status: 'completed', data: { markdown: 'Finished summary' } }));
    expect(state.summaryStatus).toBe('completed');
    expect(text()).toContain('Finished summary');
  });
});
