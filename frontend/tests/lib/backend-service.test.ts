import { beforeEach, describe, expect, mock, test } from 'bun:test';

let backendUrl = { url: 'http://127.0.0.1:5170', token: 'secret' };
const invokeMock = mock(async (command: string) => {
  if (command !== 'get_backend_url') throw new Error(`unexpected command ${command}`);
  return backendUrl;
});
mock.module('@tauri-apps/api/core', () => ({ invoke: invokeMock }));

const { backendEvents, backendFetch, getBackendHealth, jsonBody } = await import('../../src/services/backendService');
const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });

describe('backend service', () => {
  beforeEach(() => invokeMock.mockClear());

  test('reads /health with the bearer token from get_backend_url', async () => {
    const fetchMock = mock(async (_url: string, _init?: RequestInit) => json({ status: 'ok', version: '0.6.0' }));
    globalThis.fetch = fetchMock as any;
    expect(await getBackendHealth()).toEqual({ status: 'ok', version: '0.6.0' });
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:5170/health');
    expect(fetchMock.mock.calls[0][1]).toEqual({ headers: { Authorization: 'Bearer secret' } });
  });

  test('sends a JSON body and returns text answers as text', async () => {
    const fetchMock = mock(async (url: string, _init?: RequestInit) =>
      url.endsWith('/export') ? new Response('# Transcript', { headers: { 'content-type': 'text/markdown' } }) : json({ ok: 1 }));
    globalThis.fetch = fetchMock as any;
    expect(await backendFetch('/meetings/m1', jsonBody('PATCH', { title: 'T' }))).toEqual({ ok: 1 });
    expect(fetchMock.mock.calls[0][1]).toEqual({
      method: 'PATCH', body: '{"title":"T"}', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer secret' },
    });
    expect(await backendFetch('/meetings/m1/export')).toBe('# Transcript');
  });

  test('a 401 after a backend restart asks for the new URL and token once', async () => {
    const fetchMock = mock(async (url: string, init?: RequestInit) =>
      (init!.headers as Record<string, string>).Authorization === 'Bearer new' ? json([url]) : json({ detail: 'unauthorized' }, 401));
    globalThis.fetch = fetchMock as any;
    await getBackendHealth().catch(() => {}); // caches the old URL
    backendUrl = { url: 'http://127.0.0.1:6000', token: 'new' };
    expect(await backendFetch('/meetings')).toEqual(['http://127.0.0.1:6000/meetings']);
    backendUrl = { url: 'http://127.0.0.1:5170', token: 'secret' };
  });

  test('an error answer throws the backend detail', async () => {
    globalThis.fetch = mock(async () => json({ detail: 'Meeting not found: x' }, 404)) as any;
    await expect(backendFetch('/meetings/x')).rejects.toThrow('Meeting not found: x');
    globalThis.fetch = mock(async () => new Response('', { status: 401 })) as any;
    await expect(getBackendHealth()).rejects.toThrow('401');
  });
});

describe('backend events', () => {
  test('parses data events split across chunks and ignores comments', async () => {
    const chunks = [': ping\n\ndata: {"status":"pen', 'ding","progress":{"current":1}}\r\n\r\n', 'event: x\ndata: {"status":"completed"}\n\n'];
    let fetchInit: RequestInit | undefined;
    globalThis.fetch = mock(async (_url: string, init?: RequestInit) => {
      fetchInit = init;
      const encoder = new TextEncoder();
      return new Response(new ReadableStream({
        start(controller) { chunks.forEach(chunk => controller.enqueue(encoder.encode(chunk))); controller.close(); },
      }), { headers: { 'content-type': 'text/event-stream' } });
    }) as any;
    const events: unknown[] = [];
    await backendEvents('/summaries/m1/events', data => { events.push(data); }, new AbortController().signal);
    expect(events).toEqual([{ status: 'pending', progress: { current: 1 } }, { status: 'completed' }]);
    expect((fetchInit!.headers as Record<string, string>).Authorization).toBe('Bearer secret');
  });
});
