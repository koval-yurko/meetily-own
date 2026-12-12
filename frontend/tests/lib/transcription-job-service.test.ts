import { describe, expect, mock, test } from 'bun:test';

const invokeMock = mock(async () => ({ url: 'http://127.0.0.1:5170', token: 'secret' }));
mock.module('@tauri-apps/api/core', () => ({ invoke: invokeMock }));

const { cancelJob, followJob, startImportJob, startRetranscriptionJob } = await import('../../src/services/transcriptionJobService');

const sse = (...events: unknown[]) =>
  new Response(events.map(e => `data: ${JSON.stringify(e)}\n\n`).join(''), { headers: { 'content-type': 'text/event-stream' } });
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 202, headers: { 'content-type': 'application/json' } });

describe('transcription job service', () => {
  test('starts an import and a re-transcription in the sidecar', async () => {
    const fetchMock = mock(async (url: string, _init?: RequestInit) => json({ job_id: url.endsWith('/imports') ? 'import' : 'm1' }));
    globalThis.fetch = fetchMock as any;
    expect(await startImportJob({ source_path: '/a.wav', title: 'T', language: null })).toEqual({ job_id: 'import' });
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:5170/imports');
    expect(JSON.parse(fetchMock.mock.calls[0][1]!.body as string)).toEqual({ source_path: '/a.wav', title: 'T', language: null });
    expect(await startRetranscriptionJob({ meeting_id: 'm1', language: 'uk' })).toEqual({ job_id: 'm1' });
    expect(fetchMock.mock.calls[1][0]).toBe('http://127.0.0.1:5170/retranscriptions');
  });

  test('follows the progress events until the end event', async () => {
    const fetchMock = mock(async (url: string) => {
      expect(url).toBe('http://127.0.0.1:5170/transcriptions/import/events');
      return sse(
        { type: 'progress', stage: 'transcribing', progress_percentage: 40, message: 'Transcribing part 1 of 2...' },
        { type: 'complete', meeting_id: 'm2', title: 'T', segments_count: 3, duration_seconds: 25 },
      );
    });
    globalThis.fetch = fetchMock as any;
    const seen: string[] = [];
    await followJob('import', e => { seen.push(e.type); }, new AbortController().signal);
    expect(seen).toEqual(['progress', 'complete']);
  });

  test('cancels a job by id', async () => {
    const fetchMock = mock(async (_url: string, _init?: RequestInit) => json({ cancelled: true }));
    globalThis.fetch = fetchMock as any;
    expect(await cancelJob('meeting 1')).toEqual({ cancelled: true });
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:5170/transcriptions/meeting%201/cancel');
    expect(fetchMock.mock.calls[0][1]!.method).toBe('POST');
  });
});
