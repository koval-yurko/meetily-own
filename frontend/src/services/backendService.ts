import { invoke } from '@tauri-apps/api/core';

export interface BackendUrl {
  url: string;
  token: string;
}

export interface BackendHealth {
  status: string;
  version: string;
}

/** Reads /health of the Python backend sidecar; the Rust shell gives its URL and token. */
export async function getBackendHealth(): Promise<BackendHealth> {
  const { url, token } = await invoke<BackendUrl>('get_backend_url');
  const response = await fetch(`${url}/health`, { headers: { Authorization: `Bearer ${token}` } });
  if (!response.ok) throw new Error(`Backend /health returned ${response.status}`);
  return response.json();
}
