import { afterAll, afterEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
const originals = await Promise.all(['next/navigation', '../../src/lib/analytics', '../../src/components/MeetingDetails/RetranscribeDialog'].map(async path =>
  [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

let params = new URLSearchParams();
const replace = mock((_url: string) => {});
mock.module('next/navigation', () => ({ useRouter: () => ({ replace }), useSearchParams: () => params }));
mock.module('../../src/lib/analytics', () => ({ default: { trackButtonClick: () => {} } }));
mock.module('../../src/components/MeetingDetails/RetranscribeDialog', () => ({
  RetranscribeDialog: ({ open }: { open: boolean }) => <span>{open ? 'dialog-open' : 'dialog-closed'}</span>,
}));
const { TranscriptButtonGroup } = await import('../../src/components/MeetingDetails/TranscriptButtonGroup');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
  replace.mockClear();
});
const group = () => (
  <TranscriptButtonGroup transcriptCount={0} onCopyTranscript={() => {}} onOpenMeetingFolder={async () => {}} meetingId="m1" meetingFolderPath="/rec/m1" />
);
const text = () => JSON.stringify(renderer!.toJSON());

test('the re-transcription offer opens once and drops only its own address parameter', async () => {
  params = new URLSearchParams('id=m1&source=recording&retranscribe=1');
  await act(async () => { renderer = create(group()); });
  expect(text()).toContain('dialog-open');
  expect(replace).toHaveBeenCalledWith('/meeting-details?id=m1&source=recording');

  // After router.replace the parameter is gone: the open dialog stays.
  params = new URLSearchParams('id=m1&source=recording');
  await act(async () => { renderer!.update(group()); });
  expect(text()).toContain('dialog-open');
});

test('without the offer (a later visit) the dialog is not shown', async () => {
  params = new URLSearchParams('id=m1&source=recording');
  await act(async () => { renderer = create(group()); });
  expect(text()).not.toContain('dialog-open');
  expect(replace).not.toHaveBeenCalled();
});

test('re-transcribe is a regular feature: the button shows for every meeting with a recording folder', async () => {
  params = new URLSearchParams('id=m1');
  await act(async () => { renderer = create(group()); });
  expect(text()).toContain('Enhance');
});
