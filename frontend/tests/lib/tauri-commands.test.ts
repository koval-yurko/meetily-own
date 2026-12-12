import { describe, expect, test } from 'bun:test';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';

const root = join(import.meta.dir, '..', '..');
const lib = readFileSync(join(root, 'src-tauri/src/lib.rs'), 'utf8');
const handler = lib.slice(lib.indexOf('generate_handler!['));
const registered = new Set([...handler.matchAll(/(\w+),?\s*$/gm)].map((m) => m[1]));

function invokedCommands(dir: string, found = new Set<string>()): Set<string> {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) invokedCommands(path, found);
    else if (/\.(ts|tsx)$/.test(entry.name)) {
      for (const m of readFileSync(path, 'utf8').matchAll(/invoke(?:<[^()]*?>)?\(\s*['"](\w+)['"]/g)) found.add(m[1]);
    }
  }
  return found;
}

describe('Tauri commands', () => {
  test('every command the UI invokes is registered in lib.rs', () => {
    const missing = [...invokedCommands(join(root, 'src'))].filter((c) => !registered.has(c));
    expect(missing).toEqual([]);
  });

  test('the removed data-folder command stays removed', () => {
    // Settings shows only the recordings folder; the data dir has no UI.
    expect(registered.has('open_database_folder')).toBe(false);
  });
});
