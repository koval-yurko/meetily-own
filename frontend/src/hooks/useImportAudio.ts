import { useState, useEffect, useCallback, useRef } from 'react';
import { invoke } from '@tauri-apps/api/core';
import Analytics from '@/lib/analytics';
import { applyPinnedSummaryLanguageToMeeting } from '@/lib/summary-language-preferences';
import { toast } from 'sonner';
import { cancelJob, followJob, startImportJob, type JobEvent } from '@/services/transcriptionJobService';

export interface AudioFileInfo {
  path: string;
  filename: string;
  duration_seconds: number;
  size_bytes: number;
  format: string;
}

export interface ImportProgress {
  stage: string;
  progress_percentage: number;
  message: string;
}

export interface ImportResult {
  meeting_id: string;
  title: string;
  segments_count: number;
  duration_seconds: number;
}

export interface ImportError {
  error: string;
}

export type ImportStatus = 'idle' | 'validating' | 'processing' | 'complete' | 'error';

export interface UseImportAudioOptions {
  onComplete?: (result: ImportResult) => void;
  onError?: (error: string) => void;
}

export interface UseImportAudioReturn {
  status: ImportStatus;
  fileInfo: AudioFileInfo | null;
  progress: ImportProgress | null;
  error: string | null;
  isProcessing: boolean;
  isBusy: boolean;
  selectFile: () => Promise<AudioFileInfo | null>;
  validateFile: (path: string) => Promise<AudioFileInfo | null>;
  /** language: null uses Settings → Transcription; "auto" detects it. */
  startImport: (sourcePath: string, title: string, language?: string | null) => Promise<void>;
  cancelImport: () => Promise<void>;
  reset: () => void;
}

export function useImportAudio({
  onComplete,
  onError,
}: UseImportAudioOptions = {}): UseImportAudioReturn {
  const [status, setStatus] = useState<ImportStatus>('idle');
  const [fileInfo, setFileInfo] = useState<AudioFileInfo | null>(null);
  const [progress, setProgress] = useState<ImportProgress | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Stable refs for callbacks to avoid listener re-registration on every render
  const onCompleteRef = useRef(onComplete);
  const onErrorRef = useRef(onError);
  useEffect(() => { onCompleteRef.current = onComplete; }, [onComplete]);
  useEffect(() => { onErrorRef.current = onError; }, [onError]);

  // Cancellation guard: prevents late events from updating state after cancel
  const isCancelledRef = useRef(false);

  // The event stream of the running job; aborted on cancel and unmount.
  const streamRef = useRef<AbortController | null>(null);
  useEffect(() => () => streamRef.current?.abort(), []);

  const handleEvent = useCallback(async (event: JobEvent) => {
    if (isCancelledRef.current) return;
    if (event.type === 'progress') {
      setProgress(event);
      setStatus('processing');
    } else if (event.type === 'complete') {
      const result: ImportResult = {
        meeting_id: event.meeting_id,
        title: event.title ?? '',
        segments_count: event.segments_count,
        duration_seconds: event.duration_seconds,
      };
      await Analytics.track('import_audio_completed', {
        success: 'true',
        duration_seconds: result.duration_seconds.toString(),
        segments_count: result.segments_count.toString()
      });
      setStatus('complete');
      setProgress(null);
      try {
        await applyPinnedSummaryLanguageToMeeting(result.meeting_id);
      } catch (error) {
        console.warn('Failed to apply pinned summary language to imported meeting:', error);
        toast.warning('Could not apply default summary language', {
          description: 'The imported meeting was saved, but the default summary language was not applied.',
        });
      }
      onCompleteRef.current?.(result);
    } else if (!event.cancelled) {
      await Analytics.trackError('import_audio_failed', event.error);
      setStatus('error');
      setError(event.error);
      onErrorRef.current?.(event.error);
    }
  }, []);

  // Select file using native file dialog
  const selectFile = useCallback(async (): Promise<AudioFileInfo | null> => {
    setStatus('validating');
    setError(null);

    try {
      const result = await invoke<AudioFileInfo | null>('select_and_validate_audio_command');
      if (result) {
        setFileInfo(result);
        setStatus('idle');
        return result;
      } else {
        // User cancelled
        setStatus('idle');
        return null;
      }
    } catch (err: any) {
      setStatus('error');
      const errorMsg = typeof err === 'string' ? err : (err?.message || String(err) || 'Failed to validate file');
      setError(errorMsg);
      onErrorRef.current?.(errorMsg);
      return null;
    }
  }, []);

  // Validate a file from a given path (for drag-drop)
  const validateFile = useCallback(async (path: string): Promise<AudioFileInfo | null> => {
    setStatus('validating');
    setError(null);

    try {
      const result = await invoke<AudioFileInfo>('validate_audio_file_command', { path });
      setFileInfo(result);
      setStatus('idle');
      return result;
    } catch (err: any) {
      setStatus('error');
      const errorMsg = typeof err === 'string' ? err : (err?.message || String(err) || 'Failed to validate file');
      setError(errorMsg);
      onErrorRef.current?.(errorMsg);
      return null;
    }
  }, []);

  // Start the import process (the job runs in the Python sidecar through the batch STT)
  const startImport = useCallback(
    async (sourcePath: string, title: string, language?: string | null) => {
      isCancelledRef.current = false;
      setStatus('processing');
      setError(null);
      setProgress(null);

      try {
        if (fileInfo) {
          await Analytics.track('import_audio_started', {
            file_size_bytes: fileInfo.size_bytes.toString(),
            duration_seconds: fileInfo.duration_seconds.toString(),
            language: language || 'default',
          });
        }

        const { job_id } = await startImportJob({ source_path: sourcePath, title, language: language || null });
        streamRef.current?.abort();
        const controller = new AbortController();
        streamRef.current = controller;
        await followJob(job_id, handleEvent, controller.signal);
      } catch (err: any) {
        if (isCancelledRef.current || err?.name === 'AbortError') return;
        setStatus('error');
        const errorMsg = typeof err === 'string' ? err : (err?.message || String(err) || 'Failed to start import');
        setError(errorMsg);

        await Analytics.trackError('import_audio_failed', errorMsg);

        onErrorRef.current?.(errorMsg);
      }
    },
    [fileInfo, handleEvent]
  );

  // Cancel ongoing import
  const cancelImport = useCallback(async () => {
    isCancelledRef.current = true;
    try {
      await cancelJob('import');
    } catch (err: any) {
      console.error('Failed to cancel import:', err);
    }
    streamRef.current?.abort();
    setStatus('idle');
    setProgress(null);
  }, []);

  // Reset all state
  const reset = useCallback(() => {
    isCancelledRef.current = false;
    setStatus('idle');
    setFileInfo(null);
    setProgress(null);
    setError(null);
  }, []);

  return {
    status,
    fileInfo,
    progress,
    error,
    isProcessing: status === 'processing',
    isBusy: status === 'processing' || status === 'validating',
    selectFile,
    validateFile,
    startImport,
    cancelImport,
    reset,
  };
}
