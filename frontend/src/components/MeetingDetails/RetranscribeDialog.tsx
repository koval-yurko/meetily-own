import React, { useState, useEffect, useRef } from 'react';
import { RefreshCw, Globe, Loader2, AlertCircle, AlertTriangle, X } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '../ui/dialog';
import { Button } from '../ui/button';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '../ui/select';
import { toast } from 'sonner';
import { LANGUAGES } from '@/constants/languages';
import Analytics from '@/lib/analytics';
import {
  cancelJob,
  followJob,
  startRetranscriptionJob,
  type JobEvent,
  type JobProgress,
} from '@/services/transcriptionJobService';

/** The language of Settings → Transcription (the request then sends no language). */
const SETTINGS_LANGUAGE = 'settings';

export const REPLACE_WARNING =
  'This replaces the current transcript of this meeting. The summary stays as it is: generate it again after.';

interface RetranscribeDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  meetingId: string;
  meetingFolderPath: string | null;
  onComplete?: () => void;
}

/** Re-transcribes the saved recording of a meeting through the batch STT (Python sidecar). */
export function RetranscribeDialog({
  open,
  onOpenChange,
  meetingId,
  meetingFolderPath,
  onComplete,
}: RetranscribeDialogProps) {
  const [isProcessing, setIsProcessing] = useState(false);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selectedLang, setSelectedLang] = useState(SETTINGS_LANGUAGE);
  const streamRef = useRef<AbortController | null>(null);

  // Track previous open state to only reset on closed→open transition
  const prevOpenRef = useRef(false);

  useEffect(() => {
    const wasOpen = prevOpenRef.current;
    prevOpenRef.current = open;

    if (open && !wasOpen) {
      setIsProcessing(false);
      setProgress(null);
      setError(null);
      setSelectedLang(SETTINGS_LANGUAGE);
    }
  }, [open]);

  useEffect(() => () => streamRef.current?.abort(), []);

  const handleEvent = async (event: JobEvent) => {
    if (event.type === 'progress') {
      setProgress(event);
    } else if (event.type === 'complete') {
      await Analytics.track('enhance_transcript_completed', {
        success: 'true',
        duration_seconds: event.duration_seconds.toString(),
        segments_count: event.segments_count.toString()
      });
      setIsProcessing(false);
      toast.success(`Retranscription complete! ${event.segments_count} segments created.`);
      onComplete?.();
      onOpenChange(false);
    } else if (!event.cancelled) {
      await Analytics.trackError('enhance_transcript_failed', event.error);
      setIsProcessing(false);
      setError(event.error);
    }
  };

  const handleStartRetranscription = async () => {
    setIsProcessing(true);
    setError(null);
    setProgress(null);

    try {
      await Analytics.track('enhance_transcript_started', { language: selectedLang });
      const { job_id } = await startRetranscriptionJob({
        meeting_id: meetingId,
        language: selectedLang === SETTINGS_LANGUAGE ? null : selectedLang,
      });
      streamRef.current?.abort();
      const controller = new AbortController();
      streamRef.current = controller;
      await followJob(job_id, handleEvent, controller.signal);
    } catch (err: any) {
      if (err?.name === 'AbortError') return;
      setIsProcessing(false);
      const errorMsg = typeof err === 'string' ? err : (err?.message || String(err));
      setError(errorMsg);

      await Analytics.trackError('enhance_transcript_failed', errorMsg);
    }
  };

  const handleCancel = async () => {
    if (isProcessing) {
      try {
        await cancelJob(meetingId);
        toast.info('Retranscription cancelled');
      } catch (err) {
        console.error('Failed to cancel retranscription:', err);
      }
      streamRef.current?.abort();
      setIsProcessing(false);
      setProgress(null);
    }
    onOpenChange(false);
  };

  // Prevent closing during processing
  const handleOpenChange = (newOpen: boolean) => {
    if (!newOpen && isProcessing) {
      return;
    }
    onOpenChange(newOpen);
  };

  const handleEscapeKeyDown = (event: KeyboardEvent) => {
    if (isProcessing) {
      event.preventDefault();
    }
  };

  const handleInteractOutside = (event: Event) => {
    if (isProcessing) {
      event.preventDefault();
    }
  };

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogContent
        className="sm:max-w-[450px]"
        onEscapeKeyDown={handleEscapeKeyDown}
        onInteractOutside={handleInteractOutside}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {isProcessing ? (
              <>
                <Loader2 className="h-5 w-5 animate-spin text-blue-600" />
                Retranscribing...
              </>
            ) : error ? (
              <>
                <AlertCircle className="h-5 w-5 text-red-600" />
                Retranscription Failed
              </>
            ) : (
              <>
                <RefreshCw className="h-5 w-5 text-blue-600" />
                Retranscribe Meeting
              </>
            )}
          </DialogTitle>
          <DialogDescription>
            {isProcessing
              ? progress?.message || 'Processing audio...'
              : error
                ? 'An error occurred during retranscription'
                : 'Transcribe the saved recording again through the transcription service'}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          {!isProcessing && !error && (
            <div className="space-y-3">
              <div className="flex items-center gap-2">
                <Globe className="h-4 w-4 text-muted-foreground" />
                <span className="text-sm font-medium">Language</span>
              </div>
              <Select value={selectedLang} onValueChange={setSelectedLang}>
                <SelectTrigger className="w-full">
                  <SelectValue placeholder="Select language" />
                </SelectTrigger>
                <SelectContent className="max-h-60">
                  <SelectItem value={SETTINGS_LANGUAGE}>As in Settings → Transcription</SelectItem>
                  {LANGUAGES.map((lang) => (
                    <SelectItem key={lang.code} value={lang.code}>
                      {lang.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                Select a specific language to improve accuracy, or use auto-detect
              </p>
              <div className="bg-amber-50 border border-amber-200 rounded-lg p-3 flex gap-2">
                <AlertTriangle className="h-4 w-4 text-amber-600 flex-shrink-0 mt-0.5" />
                <p className="text-sm text-amber-800">{REPLACE_WARNING}</p>
              </div>
            </div>
          )}

          {isProcessing && progress && (
            <div className="space-y-2">
              <div className="relative">
                <div className="w-full bg-gray-200 rounded-full h-3">
                  <div
                    className="bg-blue-600 h-3 rounded-full transition-all duration-300 ease-out"
                    style={{ width: `${Math.min(progress.progress_percentage, 100)}%` }}
                  />
                </div>
                <div className="flex justify-between text-xs text-gray-600 mt-1">
                  <span>{progress.stage}</span>
                  <span>{Math.round(progress.progress_percentage)}%</span>
                </div>
              </div>
              <p className="text-sm text-muted-foreground text-center">
                {progress.message}
              </p>
            </div>
          )}

          {error && (
            <div className="bg-red-50 border border-red-200 rounded-lg p-3">
              <p className="text-sm text-red-800">{error}</p>
            </div>
          )}
        </div>

        <DialogFooter>
          {!isProcessing && !error && (
            <>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button
                onClick={handleStartRetranscription}
                className="bg-blue-600 hover:bg-blue-700"
                disabled={!meetingFolderPath}
              >
                <RefreshCw className="h-4 w-4 mr-2" />
                Replace Transcript
              </Button>
            </>
          )}
          {isProcessing && (
            <Button variant="outline" onClick={handleCancel}>
              <X className="h-4 w-4 mr-2" />
              Cancel
            </Button>
          )}
          {error && (
            <>
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Close
              </Button>
              <Button
                onClick={() => {
                  setError(null);
                  setProgress(null);
                }}
                variant="outline"
              >
                Try Again
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
