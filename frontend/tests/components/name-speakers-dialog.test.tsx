import { afterAll, afterEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { ReactNode } from 'react';

const paths = ['../../src/components/ui/dialog', '../../src/services/backendService', 'sonner'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

const pass = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
mock.module('../../src/components/ui/dialog', () => ({
  Dialog: pass, DialogContent: pass, DialogDescription: pass, DialogFooter: pass, DialogHeader: pass, DialogTitle: pass,
}));

const speakers = {
  has_audio: true,
  speakers: [
    { label: 'Me', name: 'Yurii', segments: 3, sample: { start: 1, end: 6 } },
    { label: 'Speaker 2', name: 'Speaker 2', segments: 1, sample: null },
  ],
};
const calls: { path: string; init?: RequestInit }[] = [];
mock.module('../../src/services/backendService', () => ({
  backendFetch: async (path: string, init?: RequestInit) => { calls.push({ path, init }); return speakers; },
  backendResponse: async (path: string) => { calls.push({ path }); return new Response(new Blob(['RIFF'])); },
  jsonBody: (method: string, body: unknown) => ({ method, body: JSON.stringify(body) }),
}));
const success = mock((_message: string, _options?: { duration: number; action: { label: string; onClick: () => void } }) => {});
mock.module('sonner', () => ({ toast: { success, error: () => {} } }));

const played: string[] = [];
globalThis.Audio = class {
  src: string; onended: (() => void) | null = null;
  constructor(src: string) { this.src = src; }
  async play() { played.push(this.src); }
  pause() {}
} as unknown as typeof Audio;
URL.createObjectURL = () => 'blob:sample';
URL.revokeObjectURL = () => {};

const { NameSpeakersDialog } = await import('../../src/components/MeetingDetails/NameSpeakersDialog');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
  calls.length = 0;
  played.length = 0;
  success.mockClear();
});

type Node = ReactTestRenderer['root'];
const nodeText = (n: Node): string => n.children.map(c => (typeof c === 'string' ? c : nodeText(c))).join('');
const button = (label: string) => renderer!.root.findAll(n => n.type === 'button' && nodeText(n).trim() === label)[0];
const input = (label: string) => renderer!.root.find(n => n.type === 'input' && n.props['aria-label'] === `Name of ${label}`);
const puts = () => calls.filter(c => c.init?.method === 'PUT').map(c => JSON.parse(String(c.init!.body)).names);

test('names are saved, the transcript reloads, and Undo restores the old names', async () => {
  const onChanged = mock(async () => {});
  const onOpenChange = mock((_open: boolean) => {});
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={onOpenChange} meetingId="m 1" onChanged={onChanged} />);
  });
  expect(calls[0].path).toBe('/meetings/m%201/speakers');
  expect(input('Me').props.value).toBe('Yurii');
  expect(input('Speaker 2').props.value).toBe(''); // no name yet: the label is the placeholder

  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Yurii' } })); // 2 speakers, 1 name
  await act(async () => { await button('Save').props.onClick(); });
  expect(puts()).toEqual([{ Me: 'Yurii', 'Speaker 2': 'Yurii' }]);
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(onOpenChange).toHaveBeenCalledWith(false);

  expect(success.mock.calls[0][1]!.duration).toBeGreaterThanOrEqual(10_000); // time to press Undo
  const undo = success.mock.calls[0][1]!.action;
  expect(undo.label).toBe('Undo');
  await act(async () => { undo.onClick(); });
  expect(puts()[1]).toEqual({ Me: 'Yurii', 'Speaker 2': 'Speaker 2' });
  expect(onChanged).toHaveBeenCalledTimes(2);
});

test('a sample plays from the clip route; a speaker without a sample cannot play', async () => {
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />);
  });
  const plays = renderer!.root.findAll(n => n.type === 'button' && String(n.props['aria-label']).startsWith('Play'));
  expect(plays[1].props.disabled).toBe(true);
  await act(async () => { await plays[0].props.onClick(); });
  expect(calls.at(-1)!.path).toBe('/meetings/m1/speakers/clip?start=1&end=6');
  expect(played).toEqual(['blob:sample']);
});

test('no <datalist>: in the WKWebView its suggestion popup stays open as a stray window', async () => {
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />);
  });
  expect(renderer!.root.findAll(n => n.type === 'datalist')).toHaveLength(0);
  expect(renderer!.root.findAll(n => n.type === 'input' && n.props.list !== undefined)).toHaveLength(0);

  const { Glob } = await import('bun');
  const srcDir = new URL('../../src/', import.meta.url).pathname;
  const offenders: string[] = [];
  for await (const file of new Glob('**/*.tsx').scan(srcDir)) {
    if (/<datalist\b/.test(await Bun.file(srcDir + file).text())) offenders.push(file);
  }
  expect(offenders).toEqual([]);
});
