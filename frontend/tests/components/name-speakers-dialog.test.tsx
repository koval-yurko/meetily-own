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
    { label: 'Me', name: 'Yurii', segments: 3, chunks: [
      { start: 1, end: 6, text: 'first line' }, { start: 10, end: 14, text: 'second line' }, { start: 20, end: 20.5, text: 'short' },
    ] },
    { label: 'Speaker 2', name: 'Speaker 2', segments: 1, chunks: [{ start: 30, end: 36, text: 'hello there' }] },
  ],
};
let failLibrary = false;
const clipGates: Promise<void>[] = []; // each clip request awaits the next gate, if any
const calls: { path: string; init?: RequestInit }[] = [];
mock.module('../../src/services/backendService', () => ({
  backendFetch: async (path: string, init?: RequestInit) => {
    calls.push({ path, init });
    if (path.endsWith('/library')) {
      if (failLibrary) throw new Error('library is down');
      return { speaker_id: 's1', sample_id: 'x1', name: JSON.parse(String(init!.body)).name === 'anna' ? 'Anna' : JSON.parse(String(init!.body)).name };
    }
    return speakers;
  },
  backendResponse: async (path: string) => { calls.push({ path }); await clipGates.shift(); return new Response(new Blob(['RIFF'])); },
  jsonBody: (method: string, body: unknown) => ({ method, body: JSON.stringify(body) }),
}));
const success = mock((_message: string, _options?: { duration: number; action: { label: string; onClick: () => void } }) => {});
const error = mock((_message: string) => {});
mock.module('sonner', () => ({ toast: { success, error } }));

const played: string[] = [];
globalThis.Audio = class {
  src: string; onended: (() => void) | null = null;
  constructor(src: string) { this.src = src; }
  async play() { played.push(this.src); }
  pause() {}
} as unknown as typeof Audio;
let urls = 0;
const revoked: string[] = [];
URL.createObjectURL = () => `blob:${++urls}`;
URL.revokeObjectURL = (url: string) => { revoked.push(url); };

const { NameSpeakersDialog } = await import('../../src/components/MeetingDetails/NameSpeakersDialog');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
  calls.length = 0;
  played.length = 0;
  revoked.length = 0;
  urls = 0;
  clipGates.length = 0;
  success.mockClear();
  failLibrary = false;
  speakers.has_audio = true;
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

const mount = async () => {
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />);
  });
};
const byLabel = (label: string) => renderer!.root.find(n => n.type === 'button' && n.props['aria-label'] === label);
const counter = () => renderer!.root.findAll(n => n.type === 'p').map(nodeText).filter(t => t.startsWith('chunk '));
const libraryPosts = () => calls.filter(c => c.path.endsWith('/library')).map(c => JSON.parse(String(c.init!.body)));

test('Prev and Next move between the chunks of a row', async () => {
  await mount();
  expect(counter()[0]).toBe('chunk 1 / 3 \u00b7 0:00:01 \u00b7 5.0 s');
  expect(byLabel('Previous chunk of Me').props.disabled).toBe(true);
  await act(async () => byLabel('Next chunk of Me').props.onClick());
  expect(counter()[0]).toBe('chunk 2 / 3 \u00b7 0:00:10 \u00b7 4.0 s');
  expect(renderer!.root.findAll(n => n.type === 'p').map(nodeText)).toContain('second line');
  await act(async () => byLabel('Next chunk of Me').props.onClick());
  expect(byLabel('Next chunk of Me').props.disabled).toBe(true);
  await act(async () => byLabel('Previous chunk of Me').props.onClick());
  expect(counter()[0]).toContain('chunk 2 / 3');
});

test('Play plays the current chunk', async () => {
  await mount();
  await act(async () => byLabel('Next chunk of Me').props.onClick());
  await act(async () => { await byLabel('Play the sample of Me').props.onClick(); });
  expect(calls.at(-1)!.path).toBe('/meetings/m1/speakers/clip?start=10&end=14');
  expect(played).toEqual(['blob:1']);
});

test('Play on another row while the first clip loads plays only the second clip', async () => {
  await mount();
  let openA!: () => void;
  clipGates.push(new Promise<void>(res => { openA = res; }));
  let first!: Promise<void>;
  await act(async () => { first = byLabel('Play the sample of Me').props.onClick(); });
  await act(async () => { await byLabel('Play the sample of Speaker 2').props.onClick(); });
  await act(async () => { openA(); await first; });
  expect(played).toEqual(['blob:1']); // the second clip only
  expect(urls).toBe(1); // the late first clip never gets a blob URL, so none leaks
  expect(revoked).toEqual([]);
});

test('Stop during a pending fetch plays nothing', async () => {
  await mount();
  let open!: () => void;
  clipGates.push(new Promise<void>(res => { open = res; }));
  let pending!: Promise<void>;
  await act(async () => { pending = byLabel('Play the sample of Me').props.onClick(); });
  await act(async () => byLabel('Stop the sample of Me').props.onClick());
  await act(async () => { open(); await pending; });
  expect(played).toEqual([]);
});

test('an edited name shows Save to library again', async () => {
  await mount();
  const save = () => byLabel('Save the chunk of Speaker 2 to the library');
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
  await act(async () => { await save().props.onClick(); });
  expect(nodeText(save())).toContain('Saved');
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anne' } }));
  expect(nodeText(save())).toBe('Save to library');
});

test('Save to library posts the chunk with the typed name and shows the library spelling', async () => {
  await mount();
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'anna' } }));
  await act(async () => { await byLabel('Save the chunk of Speaker 2 to the library').props.onClick(); });
  expect(libraryPosts()).toEqual([{ labels: ['Speaker 2'], start: 30, end: 36, name: 'anna' }]);
  expect(success.mock.calls[0][0]).toBe('Saved to library as Anna');
  expect(input('Speaker 2').props.value).toBe('Anna');
  expect(nodeText(byLabel('Save the chunk of Speaker 2 to the library'))).toContain('Saved');
});

test('Save to library is disabled for an empty name, a short chunk, no audio and Others', async () => {
  const saved = speakers.speakers;
  speakers.speakers = [...saved, { label: 'Others', name: 'Others', segments: 1, chunks: [{ start: 40, end: 45, text: 'x' }] }];
  try {
    await mount();
    const save = (l: string) => byLabel(`Save the chunk of ${l} to the library`);
    expect(save('Speaker 2').props.disabled).toBe(true); // empty name
    await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
    expect(save('Speaker 2').props.disabled).toBe(false);
    expect(save('Me').props.disabled).toBe(false); // "Me" is a normal speaker
    await act(async () => byLabel('Next chunk of Me').props.onClick());
    await act(async () => byLabel('Next chunk of Me').props.onClick());
    expect(save('Me').props.disabled).toBe(true); // 0.5 s
    await act(async () => input('Others').props.onChange({ target: { value: 'Bob' } }));
    expect(save('Others').props.disabled).toBe(true);
    speakers.has_audio = false;
    await act(async () => renderer!.update(<NameSpeakersDialog open={false} onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />));
    await act(async () => renderer!.update(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />));
    await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
    expect(save('Speaker 2').props.disabled).toBe(true);
  } finally {
    speakers.speakers = saved;
  }
});

test('a failed save shows the error and keeps Save enabled', async () => {
  await mount();
  failLibrary = true;
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
  await act(async () => { await byLabel('Save the chunk of Speaker 2 to the library').props.onClick(); });
  expect(error.mock.calls.at(-1)![0]).toContain('library is down');
  expect(byLabel('Save the chunk of Speaker 2 to the library').props.disabled).toBe(false);
  expect(nodeText(byLabel('Save the chunk of Speaker 2 to the library'))).not.toContain('Saved');
});

test('a successful library save reloads the transcript, a failed one does not', async () => {
  const changed = mock(async () => {});
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={changed} />);
  });
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
  failLibrary = true;
  await act(async () => { await byLabel('Save the chunk of Speaker 2 to the library').props.onClick(); });
  expect(changed).toHaveBeenCalledTimes(0);
  failLibrary = false;
  await act(async () => { await byLabel('Save the chunk of Speaker 2 to the library').props.onClick(); });
  expect(changed).toHaveBeenCalledTimes(1);
});

test('Save to library is disabled for a name over 40 characters', async () => {
  await mount();
  const save = () => byLabel('Save the chunk of Speaker 2 to the library');
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'x'.repeat(40) } }));
  expect(save().props.disabled).toBe(false);
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'x'.repeat(41) } }));
  expect(save().props.disabled).toBe(true);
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

test('speakers that share a saved name are one row; a name typed there goes to all of them', async () => {
  const saved = speakers.speakers;
  speakers.speakers = [
    { label: 'Speaker 1', name: 'Anna', segments: 22, chunks: [] },
    { label: 'Speaker 2', name: 'Speaker 2', segments: 18, chunks: [{ start: 3, end: 7, text: 'a' }] },
    { label: 'Speaker 4', name: 'Anna', segments: 23, chunks: [{ start: 9, end: 14, text: 'b' }] },
  ];
  try {
    await act(async () => {
      renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={() => {}} />);
    });
    const names = renderer!.root.findAll(n => n.type === 'input').map(n => n.props['aria-label']);
    expect(names).toEqual(['Name of Speaker 1, Speaker 4', 'Name of Speaker 2']);
    expect(renderer!.root.findAll(n => n.type === 'p').map(nodeText)).toContain('45 lines');

    const anna = input('Speaker 1, Speaker 4');
    expect(anna.props.value).toBe('Anna');
    await act(async () => anna.props.onChange({ target: { value: 'Anna K' } }));
    await act(async () => { await button('Save').props.onClick(); });
    expect(puts()).toEqual([{ 'Speaker 1': 'Anna K', 'Speaker 2': 'Speaker 2', 'Speaker 4': 'Anna K' }]);

    // Speaker 1 has no chunks: the row plays the chunk of Speaker 4.
    const play = renderer!.root.find(n => n.type === 'button' && n.props['aria-label'] === 'Play the sample of Speaker 1, Speaker 4');
    await act(async () => { await play.props.onClick(); });
    expect(calls.at(-1)!.path).toBe('/meetings/m1/speakers/clip?start=9&end=14');
  } finally {
    speakers.speakers = saved;
  }
});

test('the app CSP lets the <audio> element play the blob: sample (else WebKit: "The operation is not supported")', async () => {
  const conf = await Bun.file(new URL('../../src-tauri/tauri.conf.json', import.meta.url).pathname).json();
  expect(conf.app.security.csp['media-src'].split(' ')).toContain('blob:');
});

test('a failed reload after a successful library save says so and keeps "Saved"', async () => {
  const changed = mock(async () => { throw new Error('reload failed'); });
  await act(async () => {
    renderer = create(<NameSpeakersDialog open onOpenChange={() => {}} meetingId="m1" onChanged={changed} />);
  });
  error.mockClear();
  await act(async () => input('Speaker 2').props.onChange({ target: { value: 'Anna' } }));
  await act(async () => { await byLabel('Save the chunk of Speaker 2 to the library').props.onClick(); });
  expect(error.mock.calls.map(c => c[0])).toEqual(['Saved to library, but the transcript could not be refreshed: reload failed']);
  expect(nodeText(byLabel('Save the chunk of Speaker 2 to the library'))).toContain('Saved');
});

test('a row that joins several labels posts all of them', async () => {
  const saved = speakers.speakers;
  speakers.speakers = [
    { label: 'Speaker 1', name: 'Anna', segments: 2, chunks: [{ start: 3, end: 7, text: 'a' }] },
    { label: 'Speaker 4', name: 'Anna', segments: 3, chunks: [] },
  ];
  try {
    await mount();
    await act(async () => { await byLabel('Save the chunk of Speaker 1, Speaker 4 to the library').props.onClick(); });
    expect(libraryPosts()).toEqual([{ labels: ['Speaker 1', 'Speaker 4'], start: 3, end: 7, name: 'Anna' }]);
  } finally {
    speakers.speakers = saved;
  }
});
