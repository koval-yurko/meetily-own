import { afterAll, expect, mock, test } from 'bun:test';
import { act, create, type ReactTestRenderer } from 'react-test-renderer';
import type { ReactNode } from 'react';

const paths = ['../../src/components/ui/tooltip'];
const originals = await Promise.all(paths.map(async path => [path, { ...await import(path) }] as const));
afterAll(() => { for (const [path, exports] of originals) mock.module(path, () => exports); });

const pass = ({ children }: { children?: ReactNode }) => <>{children}</>;
mock.module('../../src/components/ui/tooltip', () => ({ Tooltip: pass, TooltipTrigger: pass, TooltipContent: () => null }));

const { VirtualizedTranscriptView, speakerColors } = await import('../../src/components/VirtualizedTranscriptView');

const seg = (id: string, timestamp: number, speaker?: string) => ({ id, timestamp, text: `line ${id}`, speaker });

test('each speaker gets its own color in order of appearance; a name keeps its color', () => {
  const colors = speakerColors([seg('1', 0, 'Anna'), seg('2', 1, 'Bob'), seg('3', 2), seg('4', 3, 'Anna'), seg('5', 4, 'Me')]);
  expect([...colors.keys()]).toEqual(['Anna', 'Bob', 'Me']);
  expect(new Set(colors.values()).size).toBe(3);
});

test('lines of one speaker in a row are one block: one name and one time', async () => {
  const segments = [
    seg('a', 349, 'Speaker 1'),
    seg('b', 357, 'Speaker 1'),
    seg('c', 370, 'Speaker 1'),
    seg('d', 398, 'Speaker 4'),
    seg('e', 400, 'Speaker 1'),
  ];
  let renderer: ReactTestRenderer | undefined;
  await act(async () => { renderer = create(<VirtualizedTranscriptView segments={segments} disableAutoScroll />); });
  const text = (n: ReactTestRenderer['root']): string => n.children.map(c => (typeof c === 'string' ? c : text(c))).join('');
  const titles = renderer!.root.findAll(n => n.type === 'p' && String(n.props.className).includes('font-semibold'));
  expect(titles.map(text)).toEqual(['Speaker 1', 'Speaker 4', 'Speaker 1']);
  expect(titles[0].props.className).toBe(titles[2].props.className); // same speaker, same color
  expect(titles[0].props.className).not.toBe(titles[1].props.className);

  const times = renderer!.root.findAll(n => n.type === 'span' && String(n.props.className).includes('text-gray-400')).map(text);
  expect(times).toEqual(['[05:49]', '[06:38]', '[06:40]']);
  expect(renderer!.root.findAll(n => n.type === 'p' && text(n) === 'line c')).toHaveLength(1); // no line is lost
  await act(async () => renderer!.unmount());
});
