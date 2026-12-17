import { afterAll, afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';

const paths = ['../../src/services/backendService', 'sonner'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

const library = () => ({
  speakers: [
    { id: 'a 1', name: 'Anna', samples: [{ id: 's1', seconds: 9.2, created: '2026-03-04T10:00:00Z' }, { id: 's2', seconds: 4, created: '2026-03-05T10:00:00Z' }] },
    { id: 'b2', name: 'Boris', samples: [] },
  ],
});
let listing: () => unknown = library;
let listFails = 0;
const calls: { path: string; init?: RequestInit }[] = [];
const clipGates: Promise<void>[] = [];
mock.module('../../src/services/backendService', () => ({
  backendFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (!init && listFails > 0) { listFails--; throw new Error('The transcription service refused the API key. Check the API key in Settings.'); }
    return init ? {} : listing();
  },
  backendResponse: async (path: string) => { calls.push({ path }); await clipGates.shift(); return new Response(new Blob(['RIFF'])); },
  jsonBody: (method: string, body: unknown) => ({ method, body: JSON.stringify(body) }),
}));
const error = mock((_m: string) => {});
mock.module('sonner', () => ({ toast: { success: () => {}, error } }));

const played: string[] = [];
globalThis.Audio = class {
  src: string;
  constructor(src: string) { this.src = src; }
  async play() { played.push(this.src); }
  pause() {}
} as unknown as typeof Audio;
let urls = 0;
URL.createObjectURL = () => `blob:${++urls}`;
URL.revokeObjectURL = () => {};

const { SpeakerLibrarySettings } = await import('../../src/components/SpeakerLibrarySettings');

let renderer: ReactTestRenderer | undefined;
beforeEach(() => { listing = library; listFails = 0; });
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined; calls.length = 0; played.length = 0; urls = 0; clipGates.length = 0;
});

type Node = ReactTestRenderer['root'];
const nodeText = (n: Node): string => n.children.map(c => (typeof c === 'string' ? c : nodeText(c))).join('');
const mount = async () => { await act(async () => { renderer = create(<SpeakerLibrarySettings />); }); };
const text = () => nodeText(renderer!.root);
const byLabel = (label: string) => renderer!.root.find(n => n.type === 'button' && n.props['aria-label'] === label);
const byText = (label: string) => renderer!.root.findAll(n => n.type === 'button' && nodeText(n).trim() === label)[0];
const writes = () => calls.filter(c => c.init).map(c => `${c.init!.method} ${c.path}`);

test('lists speakers and their samples', async () => {
  await mount();
  expect(text()).toContain('Anna · 2 samples');
  expect(text()).toContain('9.2 s');
  expect(text()).toContain(new Date('2026-03-04T10:00:00Z').toLocaleDateString());
});

test('plays a sample', async () => {
  await mount();
  await act(async () => { byLabel('Play sample 1 of Anna').props.onClick(); });
  expect(calls.at(-1)!.path).toBe('/speaker-library/a%201/samples/s1/audio');
  expect(played).toEqual(['blob:1']);
});

test('two quick Plays start one clip', async () => {
  await mount();
  let release!: () => void;
  clipGates.push(new Promise(r => { release = r; }));
  await act(async () => { byLabel('Play sample 1 of Anna').props.onClick(); });
  await act(async () => { byLabel('Play sample 2 of Anna').props.onClick(); });
  await act(async () => release());
  expect(played).toEqual(['blob:1']);
  expect(calls.at(-1)!.path).toBe('/speaker-library/a%201/samples/s2/audio');
});

test('renames a speaker; a bad name keeps Save disabled', async () => {
  await mount();
  await act(async () => byLabel('Rename Anna').props.onClick());
  const field = () => renderer!.root.find(n => n.type === 'input');
  for (const bad of ['  ', 'x'.repeat(41)]) {
    await act(async () => field().props.onChange({ target: { value: bad } }));
    expect(byText('Save').props.disabled).toBe(true);
  }
  await act(async () => field().props.onChange({ target: { value: ' Anna K ' } }));
  await act(async () => { await byText('Save').props.onClick(); });
  const put = calls.find(c => c.init?.method === 'PUT')!;
  expect(put.path).toBe('/speaker-library/a%201');
  expect(JSON.parse(String(put.init!.body))).toEqual({ name: 'Anna K' });
  expect(calls.filter(c => !c.init).length).toBe(2); // reloaded
});

test('deletes a speaker and removes a sample only after confirmation', async () => {
  await mount();
  await act(async () => byLabel('Delete Anna').props.onClick());
  expect(text()).toContain('Delete Anna and all samples from the speaker library?');
  await act(async () => byText('Cancel').props.onClick());
  expect(writes()).toEqual([]);
  await act(async () => byLabel('Delete Anna').props.onClick());
  await act(async () => { await byText('Delete').props.onClick(); });
  expect(writes()).toEqual(['DELETE /speaker-library/a%201']);

  await act(async () => byLabel('Remove sample 2 of Anna').props.onClick());
  expect(text()).toContain('Remove this sample from Anna?');
  await act(async () => { await byText('Delete').props.onClick(); });
  expect(writes()[1]).toBe('DELETE /speaker-library/a%201/samples/s2');
});

test('error state shows the message and Retry loads again', async () => {
  listFails = 1;
  await mount();
  expect(text()).toContain('The transcription service refused the API key. Check the API key in Settings.');
  await act(async () => { await byText('Retry').props.onClick(); });
  expect(calls.length).toBe(2);
  expect(text()).toContain('Anna · 2 samples');
});

test('empty library shows the hint', async () => {
  listing = () => ({ speakers: [] });
  await mount();
  expect(text()).toContain('Add speakers from a meeting: Name Speakers → Save to library.');
});
