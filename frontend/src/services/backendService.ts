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

/**
 * Calls the Python backend sidecar with its bearer token; the Rust shell gives the URL and token.
 * Returns the parsed JSON (or the text of a non-JSON answer) and throws an Error with the backend's message.
 */
export async function backendFetch<T = unknown>(path: string, init: RequestInit = {}): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    backend ??= invoke<BackendUrl>('get_backend_url');
    let response: Response;
    try {
      const { url, token } = await backend;
      response = await fetch(`${url}${path}`, { ...init, headers: { ...init.headers, Authorization: `Bearer ${token}` } });
    } catch (error) {
      backend = null;
      if (attempt === 0) continue; // the sidecar restarted on a new port
      throw error;
    }
    if (response.status === 401 && attempt === 0) {
      backend = null; // the sidecar restarted with a new token
      continue;
    }
    if (!response.ok) throw new Error(await errorMessage(response));
    const type = response.headers.get('content-type') ?? '';
    return (type.includes('application/json') ? response.json() : response.text()) as Promise<T>;
  }
}

/** RequestInit for a JSON body: backendFetch('/settings/model', jsonBody('PUT', config)). */
export function jsonBody(method: string, body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/** Reads /health of the Python backend sidecar. */
export function getBackendHealth(): Promise<BackendHealth> {
  return backendFetch<BackendHealth>('/health');
}
