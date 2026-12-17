import { afterAll, afterEach, beforeEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestInstance, type ReactTestRenderer } from 'react-test-renderer';
const originals = await Promise.all(['@tauri-apps/api/core'].map(async path =>
  [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

let calls: string[] = [];
let failNext: string | null = null; // the next call with this label rejects once
const record = (call: string) => {
  calls.push(call);
  if (failNext && call.startsWith(failNext)) {
    failNext = null;
    throw new Error(`${call} failed`);
  }
};
const invoke = mock(async (cmd: string, args?: Record<string, unknown>) => {
  record(`invoke ${cmd}${args ? ' ' + JSON.stringify(args) : ''}`);
});
mock.module('@tauri-apps/api/core', () => ({ invoke }));
const { storageService } = await import('../../src/services/storageService');
storageService.renameMeeting = mock(async (id: string, title: string) => { record(`rename ${id} ${title}`); });
storageService.deleteMeeting = mock(async (id: string) => { record(`delete ${id}`); });
const { default: CallPrompt } = await import('../../src/components/CallPrompt');

let renderer: ReactTestRenderer | undefined;
beforeEach(() => { calls = []; failNext = null; });
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
});

async function render(el: React.ReactElement) {
  await act(async () => { renderer = create(el); });
  return renderer!.root;
}
const text = (node: ReactTestInstance): string =>
  node.children.map((c) => (typeof c === 'string' ? c : text(c))).join('');
const button = (root: ReactTestInstance, label: string) =>
  root.find((n) => n.type === 'button' && (n.props['aria-label'] === label || text(n) === label));
const press = (b: ReactTestInstance) => act(async () => { await b.props.onClick(); });
const endProps = { meetingId: 'm1', folderPath: '/rec/Zoom call', title: 'Zoom call', error: null };

test('start sends the shown name', async () => {
  const root = await render(<CallPrompt mode="start" name="Zoom call" />);
  await press(button(root, 'Start'));
  expect(calls).toEqual(['invoke call_prompt_start {"name":"Zoom call"}']);
});

test('pencil enables editing and asks for focus', async () => {
  const root = await render(<CallPrompt mode="start" name="Zoom call" />);
  expect(root.findAllByType('input')).toHaveLength(0);
  await press(button(root, 'Edit name'));
  expect(calls).toEqual(['invoke call_prompt_begin_edit']);
  expect(root.findByType('input').props.value).toBe('Zoom call');
});

test('save renames only when the name changed', async () => {
  let root = await render(<CallPrompt mode="end" {...endProps} />);
  await press(button(root, 'Save'));
  expect(calls).toEqual(['invoke call_prompt_close_end']);

  calls = [];
  await act(async () => renderer!.unmount());
  root = await render(<CallPrompt mode="end" {...endProps} />);
  await act(async () => root.findByType('input').props.onChange({ target: { value: 'Weekly sync' } }));
  await press(button(root, 'Save'));
  expect(calls).toEqual(['rename m1 Weekly sync', 'invoke call_prompt_close_end']);
});

test('close keeps the meeting without a rename', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} />);
  await act(async () => root.findByType('input').props.onChange({ target: { value: 'Weekly sync' } }));
  await press(button(root, 'Close'));
  expect(calls).toEqual(['invoke call_prompt_close_end']);
});

test('discard deletes the meeting then the folder', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} />);
  await press(button(root, 'Discard'));
  expect(calls).toEqual([
    'delete m1',
    'invoke delete_recording_folder {"folderPath":"/rec/Zoom call"}',
    'invoke call_prompt_close_end',
  ]);
});

test('end_window_without_meeting_id_shows_error', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} meetingId={null} error="Backend is down" />);
  expect(text(root.findByProps({ role: 'alert' }))).toContain('Backend is down');
  expect(root.findAll((n) => n.type === 'button' && text(n) === 'Discard')).toHaveLength(0);
  await press(button(root, 'Close'));
  expect(calls).toEqual(['invoke call_prompt_close_end']);
});

test('a failed save shows the error and keeps the window', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} />);
  await act(async () => root.findByType('input').props.onChange({ target: { value: 'Weekly sync' } }));
  failNext = 'rename';
  await press(button(root, 'Save'));
  expect(text(root.findByProps({ role: 'alert' }))).toContain('rename m1 Weekly sync failed');
  expect(calls).toEqual(['rename m1 Weekly sync']);
});

test('a retried discard after a failed folder delete deletes only the folder', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} />);
  failNext = 'invoke delete_recording_folder';
  await press(button(root, 'Discard'));
  expect(text(root.findByProps({ role: 'alert' }))).toContain('failed');
  expect(root.findAll((n) => n.type === 'button' && text(n) === 'Save')).toHaveLength(0);

  calls = [];
  await press(button(root, 'Discard'));
  expect(calls).toEqual([
    'invoke delete_recording_folder {"folderPath":"/rec/Zoom call"}',
    'invoke call_prompt_close_end',
  ]);
});

const enter = (input: ReactTestInstance) => act(async () => { await input.props.onKeyDown({ key: 'Enter', preventDefault() {} }); });

test('enter in the start name field starts', async () => {
  const root = await render(<CallPrompt mode="start" name="Zoom call" />);
  await press(button(root, 'Edit name'));
  await act(async () => root.findByType('input').props.onChange({ target: { value: 'Standup' } }));
  calls = [];
  await enter(root.findByType('input'));
  expect(calls).toEqual(['invoke call_prompt_start {"name":"Standup"}']);
});

test('enter in the end name field saves', async () => {
  const root = await render(<CallPrompt mode="end" {...endProps} />);
  await act(async () => root.findByType('input').props.onChange({ target: { value: 'Weekly sync' } }));
  await enter(root.findByType('input'));
  expect(calls).toEqual(['rename m1 Weekly sync', 'invoke call_prompt_close_end']);
});

test('stop card sends each choice', async () => {
  const root = await render(<CallPrompt mode="stop" />);
  expect(text(root.findByType('span'))).toBe('The call ended. Stop recording?');
  await press(button(root, 'Stop'));
  await press(button(root, 'Keep going'));
  await press(button(root, 'Close'));
  expect(calls).toEqual([
    'invoke call_prompt_stop_ask {"choice":"stop"}',
    'invoke call_prompt_stop_ask {"choice":"keep"}',
    'invoke call_prompt_stop_ask {"choice":"close"}',
  ]);
});
