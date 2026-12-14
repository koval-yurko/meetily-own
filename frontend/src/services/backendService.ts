import { invoke } from '@tauri-apps/api/core';

export interface BackendUrl {
  url: string;
  token: string;
}

export interface BackendHealth {
  status: string;
  version: string;
}

let backend: Promise<BackendUrl> | null = null;

async function errorMessage(response: Response): Promise<string> {
  const text = await response.text();
  try {
    const detail = JSON.parse(text).detail;
    if (detail) return typeof detail === 'string' ? detail : JSON.stringify(detail);
  } catch {
    // not JSON
  }
  return `Backend returned ${response.status}${text ? `: ${text}` : ''}`;
}

/** Sends a request to the Python backend sidecar with its bearer token; throws an Error with the backend's message. */
export async function backendResponse(path: string, init: RequestInit): Promise<Response> {
  for (let attempt = 0; ; attempt++) {
    backend ??= invoke<BackendUrl>('get_backend_url');
    let response: Response;
    try {
      const { url, token } = await backend;
      response = await fetch(`${url}${path}`, { ...init, headers: { ...init.headers, Authorization: `Bearer ${token}` } });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      backend = null;
      if (attempt === 0) continue; // the sidecar restarted on a new port
      throw error;
    }
    if (response.status === 401 && attempt === 0) {
      backend = null; // the sidecar restarted with a new token
      continue;
    }
    if (!response.ok) throw new Error(await errorMessage(response));
    return response;
  }
}

/**
 * Calls the Python backend sidecar; the Rust shell gives the URL and token.
 * Returns the parsed JSON (or the text of a non-JSON answer) and throws an Error with the backend's message.
 */
export async function backendFetch<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await backendResponse(path, init);
  const type = response.headers.get('content-type') ?? '';
  return (type.includes('application/json') ? response.json() : response.text()) as Promise<T>;
}

/**
 * Reads a Server-Sent Events stream of the sidecar and calls onData with the JSON of each `data:` event.
 * Uses fetch because EventSource cannot send the Authorization header. Resolves when the stream ends.
 */
export async function backendEvents(
  path: string,
  onData: (data: unknown) => void | Promise<void>,
  signal: AbortSignal,
): Promise<void> {
  const response = await backendResponse(path, { signal, headers: { Accept: 'text/event-stream' } });
  if (!response.body) throw new Error('The backend sent no event stream.');
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    buffer += decoder.decode(value, { stream: !done });
    const events = buffer.split(/\r?\n\r?\n/);
    buffer = done ? '' : events.pop()!;
    for (const event of events) {
      const data = event.split(/\r?\n/)
        .filter(line => line.startsWith('data:'))
        .map(line => line.slice(5).replace(/^ /, ''))
        .join('\n');
      if (data) await onData(JSON.parse(data));
    }
    if (done) return;
  }
}

/** RequestInit for a JSON body: backendFetch('/settings/llm', jsonBody('PUT', settings)). */
export function jsonBody(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/** Reads /health of the Python backend sidecar. */
export function getBackendHealth(): Promise<BackendHealth> {
  return backendFetch<BackendHealth>('/health');
}
