import { describe, expect, test } from 'bun:test';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

const root = join(import.meta.dir, '..', '..');
const lib = readFileSync(join(root, 'src-tauri/src/lib.rs'), 'utf8');
const start = lib.indexOf('generate_handler![');
const handler = lib.slice(start, lib.indexOf('])', start));
// One `path::to::command,` per line; comment lines are skipped.
const registered = new Set(
  [...handler.matchAll(/^\s*([\w:]+),\s*$/gm)].map((m) => m[1].split('::').pop()!),
);

// Registered commands that no UI code invokes, each with the reason it stays. Empty: every command has a UI caller.
const NO_UI_CALLER: Record<string, string> = {};

function sourceFiles(dir: string, found: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) sourceFiles(path, found);
    else if (/\.(ts|tsx)$/.test(entry.name)) found.push(path);
  }
  return found;
}

const invoked = new Set<string>();
for (const file of sourceFiles(join(root, 'src'))) {
  const text = readFileSync(file, 'utf8');
  // `import { invoke as invokeTauri }` makes `invokeTauri` a caller too.
  const names = ['invoke', ...[...text.matchAll(/\binvoke as (\w+)/g)].map((m) => m[1])];
  const call = new RegExp(`\\b(?:${names.join('|')})(?:<[^()]*?>)?\\(\\s*['"](\\w+)['"]`, 'g');
  for (const m of text.matchAll(call)) invoked.add(m[1]);
}

describe('Tauri commands', () => {
  test('the parser finds the command list', () => {
    expect(registered.size).toBeGreaterThan(50);
    expect(registered.has('open_meeting_folder')).toBe(true); // called through the invokeTauri alias
  });

  test('every command the UI invokes is registered in lib.rs', () => {
    expect([...invoked].filter((c) => !registered.has(c))).toEqual([]);
  });

  test('every registered command has a UI caller or a written reason', () => {
    const unused = [...registered].filter((c) => !invoked.has(c) && !(c in NO_UI_CALLER));
    expect(unused).toEqual([]);
  });

  test('every written reason names a registered command without a UI caller', () => {
    const stale = Object.keys(NO_UI_CALLER).filter((c) => !registered.has(c) || invoked.has(c));
    expect(stale).toEqual([]);
  });
});
