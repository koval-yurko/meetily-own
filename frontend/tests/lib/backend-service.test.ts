import { describe, expect, mock, test } from 'bun:test';

const invokeMock = mock(async (command: string) => {
  if (command !== 'get_backend_url') throw new Error(`unexpected command ${command}`);
  return { url: 'http://127.0.0.1:5170', token: 'secret' };
});
mock.module('@tauri-apps/api/core', () => ({ invoke: invokeMock }));

const { getBackendHealth } = await import('../../src/services/backendService');

describe('backend service', () => {
  test('reads /health with the bearer token from get_backend_url', async () => {
    const fetchMock = mock(async (_url: string, _init?: RequestInit) =>
      new Response(JSON.stringify({ status: 'ok', version: '0.6.0' })));
    globalThis.fetch = fetchMock as any;
    expect(await getBackendHealth()).toEqual({ status: 'ok', version: '0.6.0' });
    expect(fetchMock.mock.calls[0][0]).toBe('http://127.0.0.1:5170/health');
    expect(fetchMock.mock.calls[0][1]).toEqual({ headers: { Authorization: 'Bearer secret' } });
  });

  test('a non-2xx answer is an error', async () => {
    globalThis.fetch = mock(async () => new Response('', { status: 401 })) as any;
    await expect(getBackendHealth()).rejects.toThrow('401');
  });
});
