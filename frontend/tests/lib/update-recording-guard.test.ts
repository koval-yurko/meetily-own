import { beforeEach, describe, expect, mock, test } from 'bun:test';

let recording: boolean | Error = false;
const calls: string[] = [];
const invokeMock = mock(async (command: string) => {
  calls.push(command);
  if (command === 'prepare_for_update') return null;
  if (command !== 'is_recording') throw new Error(`unexpected command ${command}`);
  if (recording instanceof Error) throw recording;
  return recording;
});
const relaunchMock = mock(async () => {});

mock.module('@tauri-apps/api/core', () => ({ invoke: invokeMock }));
mock.module('@tauri-apps/plugin-process', () => ({ relaunch: relaunchMock }));
mock.module('@tauri-apps/plugin-updater', () => ({ check: async () => null }));
mock.module('@tauri-apps/api/app', () => ({ getVersion: async () => '0.6.0' }));

const { isRecordingActive, installDownloadedUpdate, updateService, RECORDING_BLOCKS_UPDATE } = await import('../../src/services/updateService');

function fakeUpdate() {
  return { download: mock(async () => {}), install: mock(async () => { calls.push('install'); }) };
}

describe('update recording guard', () => {
  beforeEach(() => {
    recording = false;
    calls.length = 0;
    relaunchMock.mockClear();
  });

  test('reads the native recording state', async () => {
    expect(await isRecordingActive()).toBe(false);
    recording = true;
    expect(await isRecordingActive()).toBe(true);
  });

  test('a failed state check counts as recording', async () => {
    recording = new Error('IPC unavailable');
    expect(await isRecordingActive()).toBe(true);
  });

  test('no download or install while recording', async () => {
    recording = true;
    const update = fakeUpdate();
    await expect(updateService.downloadAndInstall(update as any)).rejects.toThrow(RECORDING_BLOCKS_UPDATE);
    expect(update.download).not.toHaveBeenCalled();
    expect(update.install).not.toHaveBeenCalled();
    expect(calls).not.toContain('prepare_for_update');
    expect(relaunchMock).not.toHaveBeenCalled();
  });

  test('installs and restarts when no recording runs', async () => {
    const update = fakeUpdate();
    await updateService.downloadAndInstall(update as any);
    expect(update.install).toHaveBeenCalled();
    expect(relaunchMock).toHaveBeenCalled();
    // The backend sidecar stops before the installer replaces the bundle.
    expect(calls.indexOf('prepare_for_update')).toBeGreaterThan(-1);
    expect(calls.indexOf('prepare_for_update')).toBeLessThan(calls.indexOf('install'));
  });

  test('no restart when a recording starts during the download', async () => {
    const update = fakeUpdate();
    update.download.mockImplementation(async () => {
      recording = true;
    });
    await updateService.downloadAndInstall(update as any);
    expect(update.install).toHaveBeenCalled();
    expect(relaunchMock).not.toHaveBeenCalled();
    // The sidecar keeps running while a recording runs.
    expect(calls).not.toContain('prepare_for_update');
  });

  test('installDownloadedUpdate (used by UpdateDialog) stops the sidecar before the install', async () => {
    const update = fakeUpdate();
    expect(await installDownloadedUpdate(update as any)).toBe(true);
    expect(calls.indexOf('prepare_for_update')).toBeLessThan(calls.indexOf('install'));
    expect(calls.indexOf('prepare_for_update')).toBeGreaterThan(-1);
  });
});
