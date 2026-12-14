import { afterAll, afterEach, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { ReactNode } from 'react';

const paths = ['next/navigation', '../../src/components/ui/dialog', '../../src/hooks/useImportAudio',
  '../../src/components/Sidebar/SidebarProvider', '../../src/contexts/RecordingStateContext', '../../src/lib/analytics',
  '../../src/services/transcriptionJobService', '../../src/components/ui/select'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

const pass = ({ children }: { children?: ReactNode }) => <div>{children}</div>;
mock.module('../../src/components/ui/dialog', () => ({
  Dialog: pass, DialogContent: pass, DialogDescription: pass, DialogFooter: pass, DialogHeader: pass, DialogTitle: pass,
}));
mock.module('../../src/components/ui/select', () => ({
  Select: pass, SelectContent: pass, SelectItem: pass, SelectTrigger: pass, SelectValue: pass,
}));
mock.module('next/navigation', () => ({ useRouter: () => ({ push: () => {} }) }));
mock.module('../../src/components/Sidebar/SidebarProvider', () => ({ useSidebar: () => ({ refetchMeetings: () => {} }) }));
mock.module('../../src/lib/analytics', () => ({ default: { track: async () => {}, trackError: async () => {} } }));
mock.module('../../src/services/transcriptionJobService', () => ({
  cancelJob: async () => {}, followJob: async () => {}, startRetranscriptionJob: async () => ({ job_id: 'm1' }),
}));
let isRecording = false;
mock.module('../../src/contexts/RecordingStateContext', () => ({ useRecordingState: () => ({ isRecording }) }));
const startImport = mock(async () => {});
mock.module('../../src/hooks/useImportAudio', () => ({
  useImportAudio: () => ({
    status: 'idle', progress: null, error: null, isProcessing: false, isBusy: false,
    fileInfo: { path: '/tmp/a.m4a', filename: 'a', duration_seconds: 3, size_bytes: 10, format: 'M4A' },
    selectFile: async () => null, validateFile: async () => null, startImport, cancelImport: async () => {}, reset: () => {},
  }),
}));

const { ImportAudioDialog } = await import('../../src/components/ImportAudio/ImportAudioDialog');
const { RetranscribeDialog, REPLACE_WARNING } = await import('../../src/components/MeetingDetails/RetranscribeDialog');
const { IMPORT_BLOCKED_WHILE_RECORDING } = await import('../../src/contexts/ImportDialogContext');

let renderer: ReactTestRenderer | undefined;
afterEach(async () => {
  if (renderer) await act(async () => renderer!.unmount());
  renderer = undefined;
  startImport.mockClear();
});
const text = () => JSON.stringify(renderer!.toJSON());
type Node = ReactTestRenderer['root'];
const nodeText = (n: Node): string => n.children.map(c => (typeof c === 'string' ? c : nodeText(c))).join('');
const importButton = () => renderer!.root.findAll(n => n.type === 'button' && nodeText(n).trim() === 'Import')[0];

test('import is blocked while a recording runs', async () => {
  isRecording = true;
  await act(async () => { renderer = create(<ImportAudioDialog open onOpenChange={() => {}} />); });
  expect(text()).toContain(IMPORT_BLOCKED_WHILE_RECORDING);
  expect(importButton().props.disabled).toBe(true);
  await act(async () => { await importButton().props.onClick(); });
  expect(startImport).not.toHaveBeenCalled();
});

test('import starts when no recording runs', async () => {
  isRecording = false;
  await act(async () => { renderer = create(<ImportAudioDialog open onOpenChange={() => {}} />); });
  expect(text()).not.toContain(IMPORT_BLOCKED_WHILE_RECORDING);
  expect(importButton().props.disabled).toBe(false);
  await act(async () => { await importButton().props.onClick(); });
  expect(startImport).toHaveBeenCalledWith('/tmp/a.m4a', 'a', null);
});

test('re-transcribe says that it replaces the transcript before it starts', async () => {
  await act(async () => {
    renderer = create(<RetranscribeDialog open onOpenChange={() => {}} meetingId="m1" meetingFolderPath="/rec/m1" />);
  });
  expect(text()).toContain(REPLACE_WARNING);
  expect(text()).toContain('Replace Transcript');
});
