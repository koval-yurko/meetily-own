import React from 'react';
import { afterAll, afterEach, expect, mock, spyOn, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
const paths = ['@tauri-apps/api/core', 'sonner', '../../src/contexts/RecordingStateContext', '../../src/contexts/ConfigContext', '../../src/components/DeviceSelection', '../../src/lib/analytics'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

const prefs = { save_folder: '/tmp/r', auto_save: true, file_format: 'mp4', device_selection_version: [1, 1],
  preferred_mic_device: null, preferred_system_device: null, meeting_detection_enabled: true };
const invoke = mock(async (command: string) => (command === 'get_recording_preferences' ? { ...prefs, meeting_detection_enabled: false } : undefined));
const success = mock((_message: string) => {});
const error = mock((_message: string, _options?: unknown) => {});
mock.module('@tauri-apps/api/core', () => ({ invoke }));
mock.module('sonner', () => ({ toast: { success, error } }));
mock.module('../../src/contexts/RecordingStateContext', () => ({ useRecordingState: () => ({ isRecording: false }) }));
mock.module('../../src/contexts/ConfigContext', () => ({ useConfig: () => ({ setSelectedDevices: () => {} }) }));
mock.module('../../src/components/DeviceSelection', () => ({ DeviceSelection: () => null }));
mock.module('../../src/lib/analytics', () => ({ default: { track: async () => {} } }));
const { RecordingSettings } = await import('../../src/components/RecordingSettings');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
});

test('the detection toggle saves the setting and shows its own toast', async () => {
  invoke.mockClear();
  success.mockClear();
  const loaded = { ...prefs };
  invoke.mockImplementationOnce(async () => loaded);
  await act(async () => { renderer = create(<RecordingSettings />); });
  const sw = renderer!.root.findAllByProps({ id: 'meeting-detection' })[0];
  await act(async () => { await sw.props.onCheckedChange(false); });
  expect(invoke).toHaveBeenCalledWith('set_recording_preferences',
    { preferences: expect.objectContaining({ meeting_detection_enabled: false }) });
  expect(success).toHaveBeenCalledWith('Call detection turned off');
  expect(success.mock.calls.map(c => c[0])).not.toContain('Device preferences saved');
});

test('a failed detection save shows its own error', async () => {
  invoke.mockClear();
  error.mockClear();
  invoke.mockImplementationOnce(async () => ({ ...prefs }));
  await act(async () => { renderer = create(<RecordingSettings />); });
  invoke.mockImplementationOnce(async () => { throw new Error('disk full'); });
  const logged = spyOn(console, 'error').mockImplementation(() => {});
  await act(async () => { await renderer!.root.findAllByProps({ id: 'meeting-detection' })[0].props.onCheckedChange(false); });
  logged.mockRestore();
  expect(error).toHaveBeenCalledWith('Failed to save the call detection setting', { description: 'disk full' });
});
