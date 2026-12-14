export const AUTO_START_KEYS = { flag: 'autoStartRecording', title: 'autoStartMeetingTitle', detected: 'autoStartDetected' } as const;
export const DETECTED_RECORDING_KEY = 'detectedRecording';

export function takeAutoStartRequest(storage: Storage): { title: string | null; detected: boolean } | null {
  const requested = storage.getItem(AUTO_START_KEYS.flag) === 'true';
  const title = storage.getItem(AUTO_START_KEYS.title);
  const detected = storage.getItem(AUTO_START_KEYS.detected) === 'true';
  Object.values(AUTO_START_KEYS).forEach(key => storage.removeItem(key));
  return requested ? { title, detected } : null;
}
