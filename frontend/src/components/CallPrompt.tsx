'use client';

import { useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { Pencil, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { storageService } from '@/services/storageService';

export type CallPromptProps =
  | { mode: 'start'; name: string }
  | { mode: 'stop' }
  | { mode: 'end'; meetingId: string | null; folderPath: string | null; title: string; error: string | null };

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const onEnter = (action: () => unknown) => (e: React.KeyboardEvent) => {
  if (e.key === 'Enter') {
    e.preventDefault();
    action();
  }
};

/** The meeting-detection panels: ask to record a detected call, ask to stop a manual recording whose call
 * ended, then keep or discard the saved meeting. */
export default function CallPrompt(props: CallPromptProps) {
  if (props.mode === 'start') return <StartPrompt name={props.name} />;
  if (props.mode === 'stop') return <StopPrompt />;
  return <EndPrompt {...props} />;
}

function StopPrompt() {
  const choose = (choice: 'stop' | 'keep' | 'close') => invoke('call_prompt_stop_ask', { choice });
  return (
    <div className="flex h-screen flex-col justify-between bg-white p-3 text-sm">
      <div className="flex items-center justify-between">
        <span>The call ended. Stop recording?</span>
        <Button variant="ghost" size="icon" className="h-6 w-6" aria-label="Close" onClick={() => choose('close')}>
          <X />
        </Button>
      </div>
      <div className="flex justify-end gap-2">
        <Button variant="outline" size="sm" onClick={() => choose('keep')}>Keep going</Button>
        <Button size="sm" onClick={() => choose('stop')}>Stop</Button>
      </div>
    </div>
  );
}

function StartPrompt({ name: initialName }: { name: string }) {
  const [name, setName] = useState(initialName);
  const [editing, setEditing] = useState(false);

  const start = () => invoke('call_prompt_start', { name: name.trim() });
  const edit = async () => {
    setEditing(true);
    await invoke('call_prompt_begin_edit'); // the only moment the panel takes the keyboard
  };

  return (
    <div className="flex h-screen flex-col justify-between bg-white p-3 text-sm">
      <div className="flex items-center gap-2">
        <span className="text-gray-500">Meeting</span>
        {editing ? (
          <Input autoFocus value={name} onChange={(e) => setName(e.target.value)} onKeyDown={onEnter(start)} className="h-7" />
        ) : (
          <>
            <span className="flex-1 truncate font-medium">{name}</span>
            <Button variant="ghost" size="icon" className="h-7 w-7" aria-label="Edit name" onClick={edit}>
              <Pencil />
            </Button>
          </>
        )}
      </div>
      <div className="flex justify-end gap-2">
        <Button variant="outline" size="sm" onClick={() => invoke('call_prompt_cancel')}>Cancel</Button>
        <Button size="sm" onClick={start}>Start</Button>
      </div>
    </div>
  );
}

function EndPrompt({ meetingId, folderPath, title: savedTitle, error }: Extract<CallPromptProps, { mode: 'end' }>) {
  const [title, setTitle] = useState(savedTitle);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  // Set once the meeting rows are gone: a retried Discard deletes only the folder, and Save is hidden.
  const [deleted, setDeleted] = useState(false);
  const close = () => invoke('call_prompt_close_end');

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    setFailure(null);
    try {
      await work();
      await close();
    } catch (e) {
      setFailure(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  if (!meetingId) {
    return (
      <div className="flex h-screen flex-col justify-between bg-white p-3 text-sm">
        <p role="alert" className="text-red-600">
          The meeting could not be saved: {error ?? 'Unknown error'}. The recording stays in its folder.
        </p>
        <div className="flex justify-end">
          <Button size="sm" onClick={close}>Close</Button>
        </div>
      </div>
    );
  }

  const save = () => run(async () => {
    const t = title.trim();
    if (t && t !== savedTitle) await storageService.renameMeeting(meetingId, t);
  });
  const discard = () => run(async () => {
    if (!deleted) {
      await storageService.deleteMeeting(meetingId);
      setDeleted(true);
    }
    if (folderPath) await invoke('delete_recording_folder', { folderPath });
  });

  return (
    <div className="flex h-screen flex-col justify-between bg-white p-3 text-sm">
      <div className="flex items-center justify-between">
        {/* A failed Save or Discard replaces the question: the 110 px panel has no room for another line. */}
        {failure ? <span role="alert" className="truncate text-red-600">{failure}</span> : <span>Call ended. Save this recording?</span>}
        <Button variant="ghost" size="icon" className="h-6 w-6" aria-label="Close" onClick={close} disabled={busy}>
          <X />
        </Button>
      </div>
      <div className="flex items-center gap-2">
        <span className="text-gray-500">Meeting</span>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} onKeyDown={onEnter(() => !busy && !deleted && save())} className="h-7" />
      </div>
      <div className="flex justify-end gap-2">
        <Button variant="outline" size="sm" onClick={discard} disabled={busy}>Discard</Button>
        {!deleted && <Button size="sm" onClick={save} disabled={busy}>Save</Button>}
      </div>
    </div>
  );
}
