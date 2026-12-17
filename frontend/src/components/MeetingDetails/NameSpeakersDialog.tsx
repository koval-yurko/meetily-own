"use client";

import { useEffect, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Loader2, Play, Square, Users } from 'lucide-react';
import { toast } from 'sonner';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '../ui/dialog';
import { Button } from '../ui/button';
import { Input } from '../ui/input';
import { backendFetch, backendResponse, jsonBody } from '@/services/backendService';

interface Chunk {
  start: number;
  end: number;
  text: string;
}

interface Speaker {
  label: string;
  name: string;
  segments: number;
  chunks: Chunk[];
}

interface SpeakersResponse {
  has_audio: boolean;
  speakers: Speaker[];
}

interface NameSpeakersDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  meetingId: string;
  onChanged: () => Promise<void> | void;
}

/** label -> name; a name equal to the label means "no name". */
type Names = Record<string, string>;

const namesOf = (speakers: Speaker[]): Names => Object.fromEntries(speakers.map(s => [s.label, s.name]));

/** One dialog row: the labels that already share a saved name (diarization splits a person into several labels). */
interface Row {
  key: string;
  labels: string[];
  segments: number;
  chunks: Chunk[];
}

function rowsOf(speakers: Speaker[]): Row[] {
  const rows = new Map<string, Row>();
  for (const s of speakers) {
    const key = s.name; // the shown name: the label itself when the speaker has no name
    const row = rows.get(key);
    if (row) {
      row.labels.push(s.label);
      row.segments += s.segments;
      row.chunks.push(...s.chunks);
    } else {
      rows.set(key, { key, labels: [s.label], segments: s.segments, chunks: [...s.chunks] });
    }
  }
  return [...rows.values()].map(row => ({ ...row, chunks: row.chunks.sort((a, b) => a.start - b.start) }));
}

const clock = (seconds: number) => {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

/** Gives names to the speaker labels of a meeting ("Me", "Others", "Speaker N"), with a short audio sample of each. */
export function NameSpeakersDialog({ open, onOpenChange, meetingId, onChanged }: NameSpeakersDialogProps) {
  const [data, setData] = useState<SpeakersResponse | null>(null);
  const [names, setNames] = useState<Names>({});
  const [saving, setSaving] = useState(false);
  const [playing, setPlaying] = useState<string | null>(null);
  const [position, setPosition] = useState<Record<string, number>>({}); // row key -> chunk index
  const [saved, setSaved] = useState<Set<string>>(new Set()); // `${row key}@${chunk start}@${name}`, only while the dialog is open
  const [savingChunk, setSavingChunk] = useState<string | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const path = `/meetings/${encodeURIComponent(meetingId)}/speakers`;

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

  useEffect(() => {
    if (!open) {
      stop();
      return;
    }
    setData(null);
    setPosition({});
    setSaved(new Set());
    backendFetch<SpeakersResponse>(path)
      .then(result => {
        setData(result);
        setNames(namesOf(result.speakers));
      })
      .catch(error => {
        toast.error(`Could not load the speakers: ${error instanceof Error ? error.message : error}`);
        onOpenChange(false);
      });
  }, [open, path]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => stop, []);

  const play = async (row: Row) => {
    stop();
    const chunk = row.chunks[position[row.key] ?? 0];
    if (!chunk) return;
    const id = request.current;
    setPlaying(row.key);
    try {
      const { start, end } = chunk;
      const response = await backendResponse(`${path}/clip?start=${start}&end=${end}`, {});
      const blob = await response.blob();
      if (request.current !== id) return; // stopped or replaced while loading
      const player = new Audio(URL.createObjectURL(blob));
      audio.current = player;
      player.onended = stop;
      await player.play();
    } catch (error) {
      if (request.current !== id) return;
      stop();
      toast.error(`Could not play the sample: ${error instanceof Error ? error.message : error}`);
    }
  };

  const saveToLibrary = async (row: Row, chunk: Chunk, name: string) => {
    const id = `${row.key}@${chunk.start}@${name}`;
    setSavingChunk(id);
    try {
      const result = await backendFetch<{ name: string }>(
        `${path}/library`,
        jsonBody('POST', { labels: row.labels, start: chunk.start, end: chunk.end, name }),
      );
      setNames(prev => ({ ...prev, ...Object.fromEntries(row.labels.map(l => [l, result.name])) }));
      setSaved(prev => new Set(prev).add(`${row.key}@${chunk.start}@${result.name}`));
      toast.success(`Saved to library as ${result.name}`);
    } catch (error) {
      toast.error(`Could not save to the library: ${error instanceof Error ? error.message : error}`);
      setSavingChunk(null);
      return;
    }
    try {
      await onChanged(); // the server wrote the meeting's names
    } catch (error) {
      toast.error(`Saved to library, but the transcript could not be refreshed: ${error instanceof Error ? error.message : error}`);
    } finally {
      setSavingChunk(null);
    }
  };

  const save = async (next: Names) => {
    const response = await backendFetch<SpeakersResponse>(path, jsonBody('PUT', { names: next }));
    await onChanged();
    return response;
  };

  const handleSave = async () => {
    if (!data) return;
    const previous = namesOf(data.speakers);
    setSaving(true);
    try {
      await save(names);
      onOpenChange(false);
      toast.success('Speaker names saved', {
        duration: 10_000, // time to press Undo
        action: {
          label: 'Undo',
          onClick: () => {
            save(previous).catch(error => toast.error(`Undo failed: ${error instanceof Error ? error.message : error}`));
          },
        },
      });
    } catch (error) {
      toast.error(`Could not save the names: ${error instanceof Error ? error.message : error}`);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[480px]">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Users className="h-5 w-5" />
            Name Speakers
          </DialogTitle>
          <DialogDescription>
            Listen to each speaker's lines, type a name, and save good lines to the speaker library.
          </DialogDescription>
        </DialogHeader>

        {!data ? (
          <div className="flex justify-center py-6"><Loader2 className="h-5 w-5 animate-spin text-gray-400" /></div>
        ) : data.speakers.length === 0 ? (
          <p className="text-sm text-gray-600 py-2">
            This transcript has no speakers. New recordings mark your own voice as &quot;Me&quot;. For other speakers,
            turn on &quot;Speakers in imports and re-transcriptions&quot; in Settings → Transcription and use Enhance.
          </p>
        ) : (
          <div className="space-y-3 max-h-[50vh] overflow-y-auto py-1">
            {rowsOf(data.speakers).map(row => {
              const title = row.labels.join(', ');
              const name = names[row.labels[0]];
              const typed = name === row.labels[0] ? '' : name ?? '';
              const index = Math.min(position[row.key] ?? 0, row.chunks.length - 1);
              const chunk: Chunk | undefined = row.chunks[index];
              const move = (to: number) => {
                stop();
                setPosition(prev => ({ ...prev, [row.key]: to }));
              };
              const chunkId = chunk && `${row.key}@${chunk.start}@${typed.trim()}`;
              return (
                <div key={row.key} className="space-y-1">
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="shrink-0"
                      disabled={!data.has_audio || !chunk}
                      onClick={() => (playing === row.key ? stop() : play(row))}
                      title={!data.has_audio ? 'This meeting has no audio file' : playing === row.key ? 'Stop' : 'Play a sample'}
                      aria-label={`${playing === row.key ? 'Stop' : 'Play'} the sample of ${title}`}
                    >
                      {playing === row.key ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
                    </Button>
                    <div className="w-28 shrink-0">
                      <p className="text-sm font-medium text-gray-800 truncate" title={title}>{title}</p>
                      <p className="text-xs text-gray-500">{row.segments} {row.segments === 1 ? 'line' : 'lines'}</p>
                    </div>
                    <Input
                      value={typed}
                      placeholder={row.labels[0]}
                      maxLength={100}
                      aria-label={`Name of ${title}`}
                      onChange={e => {
                        const value = e.target.value;
                        setNames(prev => ({ ...prev, ...Object.fromEntries(row.labels.map(l => [l, value])) }));
                      }}
                    />
                  </div>
                  {chunk && (
                    <>
                      <p className="text-xs text-gray-600 line-clamp-2" title={chunk.text}>{chunk.text}</p>
                      <div className="flex items-center gap-2">
                        <Button type="button" variant="outline" size="sm" disabled={index === 0}
                          onClick={() => move(index - 1)} aria-label={`Previous chunk of ${title}`}>
                          <ChevronLeft className="h-4 w-4" />
                        </Button>
                        <Button type="button" variant="outline" size="sm" disabled={index >= row.chunks.length - 1}
                          onClick={() => move(index + 1)} aria-label={`Next chunk of ${title}`}>
                          <ChevronRight className="h-4 w-4" />
                        </Button>
                        <p className="text-xs text-gray-500 flex-1">
                          {`chunk ${index + 1} / ${row.chunks.length} \u00b7 ${clock(chunk.start)} \u00b7 ${(chunk.end - chunk.start).toFixed(1)} s`}
                        </p>
                        <Button type="button" variant="outline" size="sm"
                          disabled={!data.has_audio || !typed.trim() || typed.trim().length > 40 || chunk.end - chunk.start < 1 || row.labels.includes('Others') || savingChunk !== null}
                          onClick={() => saveToLibrary(row, chunk, typed.trim())}
                          title={row.labels.includes('Others') ? 'Others cannot be saved to the library' : undefined}
                          aria-label={`Save the chunk of ${title} to the library`}>
                          {savingChunk === chunkId && <Loader2 className="h-4 w-4 animate-spin mr-2" />}
                          {saved.has(chunkId!) ? 'Saved' : 'Save to library'}
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        )}
        {data && data.speakers.length > 0 && (
          <p className="text-xs text-gray-500">Saved chunks are uploaded to the transcription service as voice samples.</p>
        )}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button onClick={handleSave} disabled={!data || data.speakers.length === 0 || saving}>
            {saving && <Loader2 className="h-4 w-4 animate-spin mr-2" />}
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
