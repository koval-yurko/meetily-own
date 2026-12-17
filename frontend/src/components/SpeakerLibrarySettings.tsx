"use client";

import { useEffect, useRef, useState } from 'react';
import { Loader2, Pencil, Play, Square, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { ConfirmationModal } from './ConfirmationModel/confirmation-modal';
import { backendFetch, backendResponse, jsonBody } from '@/services/backendService';

interface Sample { id: string; seconds: number; created: string }
interface LibrarySpeaker { id: string; name: string; samples: Sample[] }

const messageOf = (error: unknown) => (error instanceof Error ? error.message : String(error));
const base = (id: string) => `/speaker-library/${encodeURIComponent(id)}`;

/** Settings → Speakers: the voices saved in the speaker library, with their samples. */
export function SpeakerLibrarySettings() {
  const [speakers, setSpeakers] = useState<LibrarySpeaker[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState<{ id: string; name: string } | null>(null);
  const [confirm, setConfirm] = useState<{ text: string; run: () => Promise<unknown>; failure: string } | null>(null);
  const [renameBusy, setRenameBusy] = useState(false);
  const renameRunning = useRef(false); // set at once: state would lag behind two quick Enters
  const [playing, setPlaying] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const request = useRef(0); // bumped by stop(): a clip still loading must not start

  const stop = () => {
    request.current++;
    if (audio.current) {
      audio.current.pause();
      URL.revokeObjectURL(audio.current.src);
      audio.current = null;
    }
    setPlaying(null);
  };

  const load = async () => {
    try {
      setSpeakers((await backendFetch<{ speakers: LibrarySpeaker[] }>('/speaker-library')).speakers);
      setLoadError(null);
    } catch (error) {
      setLoadError(messageOf(error));
    }
  };

  useEffect(() => { load(); return stop; }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const play = async (speaker: LibrarySpeaker, sample: Sample) => {
    stop();
    const id = request.current;
    setPlaying(sample.id);
    try {
      const response = await backendResponse(`${base(speaker.id)}/samples/${encodeURIComponent(sample.id)}/audio`, {});
      const blob = await response.blob();
      if (request.current !== id) return;
      const player = new Audio(URL.createObjectURL(blob));
      audio.current = player;
      player.onended = stop;
      await player.play();
    } catch (error) {
      if (request.current !== id) return;
      stop();
      toast.error(`Could not play the sample: ${messageOf(error)}`);
    }
  };

  /** Runs a write, reloads the list, and reports failure with a toast. Returns whether it worked. */
  const run = async (action: () => Promise<unknown>, failure: string) => {
    try {
      await action();
    } catch (error) {
      toast.error(`${failure}: ${messageOf(error)}`);
      return false;
    }
    await load();
    return true;
  };

  const saveRename = async () => {
    if (renameRunning.current) return;
    renameRunning.current = true;
    setRenameBusy(true);
    const target = renaming!;
    try {
      if (await run(() => backendFetch(base(target.id), jsonBody('PUT', { name: target.name.trim() })), 'Could not rename the speaker')) {
        setRenaming(null);
      }
    } finally {
      renameRunning.current = false;
      setRenameBusy(false);
    }
  };

  const confirmed = async () => {
    const pending = confirm!;
    setConfirm(null);
    stop();
    await run(pending.run, pending.failure);
  };

  if (loadError) {
    return (
      <div className="max-w-xl space-y-2">
        <p className="text-sm text-red-600">{loadError}</p>
        <Button variant="outline" size="sm" onClick={load}>Retry</Button>
      </div>
    );
  }
  if (!speakers) return <div className="flex py-6"><Loader2 className="h-5 w-5 animate-spin text-gray-400" /></div>;

  const nameOk = renaming !== null && renaming.name.trim().length >= 1 && renaming.name.trim().length <= 40;

  return (
    <div className="max-w-xl space-y-4">
      <h3 className="text-lg font-semibold">Speaker library</h3>
      {speakers.length === 0 && (
        <p className="text-sm text-gray-600">Add speakers from a meeting: Name Speakers → Save to library.</p>
      )}
      {speakers.map(speaker => (
        <div key={speaker.id} className="border rounded-md p-3 space-y-2">
          <div className="flex items-center gap-2">
            {renaming?.id === speaker.id ? (
              <>
                <Input
                  value={renaming.name}
                  aria-label={`New name of ${speaker.name}`}
                  onChange={e => setRenaming({ id: speaker.id, name: e.target.value })}
                  onKeyDown={e => { if (e.key === 'Enter' && !e.nativeEvent.isComposing && nameOk) saveRename(); }}
                />
                <Button size="sm" disabled={!nameOk || renameBusy} onClick={saveRename}>Save</Button>
                <Button size="sm" variant="outline" onClick={() => setRenaming(null)}>Cancel</Button>
              </>
            ) : (
              <>
                <p className="flex-1 font-medium text-gray-800">
                  {`${speaker.name} · ${speaker.samples.length} ${speaker.samples.length === 1 ? 'sample' : 'samples'}`}
                </p>
                <Button size="sm" variant="outline" aria-label={`Rename ${speaker.name}`}
                  onClick={() => setRenaming({ id: speaker.id, name: speaker.name })}>
                  <Pencil className="h-4 w-4" />
                </Button>
                <Button size="sm" variant="outline" aria-label={`Delete ${speaker.name}`}
                  onClick={() => setConfirm({
                    text: `Delete ${speaker.name} and all samples from the speaker library?`,
                    run: () => backendFetch(base(speaker.id), { method: 'DELETE' }),
                    failure: 'Could not delete',
                  })}>
                  <Trash2 className="h-4 w-4" />
                </Button>
              </>
            )}
          </div>
          {speaker.samples.map((sample, index) => (
            <div key={sample.id} className="flex items-center gap-2 text-sm text-gray-600">
              <Button size="sm" variant="outline"
                aria-label={`${playing === sample.id ? 'Stop' : 'Play'} sample ${index + 1} of ${speaker.name}`}
                onClick={() => (playing === sample.id ? stop() : play(speaker, sample))}>
                {playing === sample.id ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
              </Button>
              <span className="flex-1">{`${sample.seconds.toFixed(1)} s · ${new Date(sample.created).toLocaleDateString()}`}</span>
              <Button size="sm" variant="outline" aria-label={`Remove sample ${index + 1} of ${speaker.name}`}
                onClick={() => setConfirm({
                  text: `Remove this sample from ${speaker.name}?`,
                  run: () => backendFetch(`${base(speaker.id)}/samples/${encodeURIComponent(sample.id)}`, { method: 'DELETE' }),
                  failure: 'Could not remove the sample',
                })}>
                <Trash2 className="h-4 w-4" />
              </Button>
            </div>
          ))}
        </div>
      ))}
      <ConfirmationModal isOpen={confirm !== null} text={confirm?.text ?? ''} onConfirm={confirmed} onCancel={() => setConfirm(null)} />
    </div>
  );
}
