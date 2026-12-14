import { invoke } from '@tauri-apps/api/core';
import { RecordingStatus } from '@/contexts/RecordingStateContext';
export const AUTO_START_KEYS = { flag: 'autoStartRecording', title: 'autoStartMeetingTitle', detected: 'autoStartDetected' } as const;
/** Sent by recording_control.rs when the main window is already on `/`: a reload would abort a running save. */
export const AUTO_START_EVENT = 'meetily-auto-start';
const DETECTED_RECORDING_KEY = 'detectedRecording';

export function takeAutoStartRequest(storage: Storage): { title: string | null; detected: boolean } | null {
  const requested = storage.getItem(AUTO_START_KEYS.flag) === 'true';
  const title = storage.getItem(AUTO_START_KEYS.title);
  const detected = storage.getItem(AUTO_START_KEYS.detected) === 'true';
  Object.values(AUTO_START_KEYS).forEach(key => storage.removeItem(key));
  return requested ? { title, detected } : null;
}

export function markDetectedRecording(storage: Storage, detected: boolean): void {
  if (detected) storage.setItem(DETECTED_RECORDING_KEY, 'true');
  else storage.removeItem(DETECTED_RECORDING_KEY);
}

export function takeDetectedRecording(storage: Storage): boolean {
  const detected = storage.getItem(DETECTED_RECORDING_KEY) === 'true';
  storage.removeItem(DETECTED_RECORDING_KEY);
  return detected;
}

/** What a detected recording's end window gets: once a meeting was saved, a later failure never says it was not. */
export function detectedSaveReport(savedMeetingId: string | null, error: string | null): { meetingId: string | null; error?: string } {
  return savedMeetingId ? { meetingId: savedMeetingId } : { meetingId: null, error: error ?? 'The recording was not saved.' };
}

// The previous recording's stop and save still run: a new start now would clear its transcript.
const SAVE_IN_PROGRESS: RecordingStatus[] = [
  RecordingStatus.STOPPING, RecordingStatus.PROCESSING_TRANSCRIPTS, RecordingStatus.SAVING, RecordingStatus.COMPLETED,
];

export function canAutoStart(status: RecordingStatus, isRecording: boolean, isAutoStarting: boolean): boolean {
  return !isRecording && !isAutoStarting && !SAVE_IN_PROGRESS.includes(status);
}

/** A detected start runs in the hidden main window, where an alert shows nothing: notify instead. */
export async function reportAutoStartFailure(detected: boolean, errorMsg: string): Promise<void> {
  if (!detected) return alert(`Failed to start recording.\n\n${errorMsg}`);
  try {
    await invoke('detected_start_failed');
  } catch (e) {
    console.warn('Could not report the failed detected start:', e);
  }
}

/** Running stops in this window (useRecordingStop has two instances): the start script does not reload the page while above 0. */
type SaveMarks = { __meetilySavesInProgress?: number };

export function beginSave(saves: SaveMarks): void {
  saves.__meetilySavesInProgress = (saves.__meetilySavesInProgress ?? 0) + 1;
}

export function endSave(saves: SaveMarks): void {
  saves.__meetilySavesInProgress = Math.max(0, (saves.__meetilySavesInProgress ?? 0) - 1);
}

/** The main window's message when a stop's save step throws: once the meeting exists, it was not a failed save. */
export function saveFailureNotice(savedMeetingId: string | null, error: string): { title: string; description: string } {
  return savedMeetingId
    ? { title: 'Meeting saved with a problem', description: `The meeting was saved, but a later step failed: ${error}` }
    : { title: 'Failed to save meeting', description: error };
}

/** A start requested during a save on another page waited for it (recording_control.rs): open `/`, where it runs. */
export function openPendingStart(storage: Storage, pathname: string, openHome: () => void): void {
  if (storage.getItem(AUTO_START_KEYS.flag) === 'true' && pathname !== '/') openHome();
}

/**
 * After a save, the meeting page opens (and auto-summarizes). A start requested during the save runs on `/`,
 * so the window goes or stays there and the auto-summary is requested from here. The save mark ends last:
 * until this step ran, a new start must not reload the page.
 */
export function afterRecordingSaved(
  storage: Storage, saves: SaveMarks, autoSummary: boolean, pathname: string,
  openMeeting: () => void, requestSummary: () => void, openHome: () => void,
): void {
  try {
    if (storage.getItem(AUTO_START_KEYS.flag) !== 'true') {
      openMeeting();
    } else {
      if (autoSummary) requestSummary();
      openPendingStart(storage, pathname, openHome);
    }
  } finally {
    endSave(saves); // a throwing step must not block later starts for the window's life
  }
}

/** The end of a stop: without a scheduled afterRecordingSaved (nothing saved, or a later step threw) it ends the mark and opens a waiting start. */
export function finishStop(postSaveScheduled: boolean, storage: Storage, saves: SaveMarks, pathname: string, openHome: () => void): void {
  if (postSaveScheduled) return;
  endSave(saves);
  openPendingStart(storage, pathname, openHome);
}
