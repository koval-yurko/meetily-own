/**
 * Audio import and re-transcription jobs in the Python sidecar (batch STT).
 * Routes: POST /imports, POST /retranscriptions, GET /transcriptions/{job}/events (SSE),
 * POST /transcriptions/{job}/cancel. 1 job runs at a time.
 */
import { backendEvents, backendFetch, jsonBody } from '@/services/backendService';

export interface JobProgress {
  stage: string;
  progress_percentage: number;
  message: string;
  meeting_id?: string;
}

export type JobEvent =
  | ({ type: 'progress' } & JobProgress)
  | {
      type: 'complete';
      meeting_id: string;
      title?: string;
      segments_count: number;
      duration_seconds: number;
      language?: string | null;
    }
  | { type: 'error'; error: string; kind?: string | null; cancelled?: boolean };

/** `language`: null or omitted uses the language of Settings → Transcription; "auto" detects it. */
export function startImportJob(body: { source_path: string; title: string; language?: string | null }) {
  return backendFetch<{ job_id: string }>('/imports', jsonBody('POST', body));
}

export function startRetranscriptionJob(body: { meeting_id: string; language?: string | null }) {
  return backendFetch<{ job_id: string }>('/retranscriptions', jsonBody('POST', body));
}

/** Calls onEvent for each event until the job ends (complete or error). */
export function followJob(jobId: string, onEvent: (event: JobEvent) => void | Promise<void>, signal: AbortSignal) {
  return backendEvents(`/transcriptions/${encodeURIComponent(jobId)}/events`, data => onEvent(data as JobEvent), signal);
}

export function cancelJob(jobId: string) {
  return backendFetch<{ cancelled: boolean }>(`/transcriptions/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' });
}
