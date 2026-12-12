import { afterAll, afterEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
const originals = await Promise.all(['@tauri-apps/api/core', '@tauri-apps/plugin-store', '../../src/lib/analytics'].map(async path =>
  [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

let available = false;
mock.module('@tauri-apps/api/core', () => ({
  invoke: mock(async (cmd: string) => (cmd === 'analytics_available' ? available : undefined)),
}));
mock.module('@tauri-apps/plugin-store', () => ({ load: async () => ({ get: async () => null, set: async () => {}, save: async () => {} }) }));
const analytics = { getPersistentUserId: async () => 'u', track: async () => {} };
mock.module('../../src/lib/analytics', () => ({ default: analytics, Analytics: analytics }));
const { default: AnalyticsConsentSwitch } = await import('../../src/components/AnalyticsConsentSwitch');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
});

async function render(withKey: boolean) {
  available = withKey;
  await act(async () => {
    renderer = create(<AnalyticsConsentSwitch />);
  });
  return JSON.stringify(renderer!.toJSON());
}

test('a build without a PostHog key shows no analytics switch', async () => {
  expect(await render(false)).not.toContain('Usage Analytics');
});

test('a build with a PostHog key shows the analytics switch', async () => {
  expect(await render(true)).toContain('Usage Analytics');
});
