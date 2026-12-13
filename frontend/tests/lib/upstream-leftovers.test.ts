import { describe, expect, test } from 'bun:test';
import { readdirSync, readFileSync } from 'fs';
import { join } from 'path';
import { createHash } from 'crypto';

const root = join(import.meta.dir, '..', '..');

function files(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) files(path, out);
    else if (/\.(ts|tsx|rs|json)$/.test(entry.name)) out.push(path);
  }
  return out;
}

const sources = [
  ...files(join(root, 'src')),
  ...files(join(root, 'src-tauri/src')),
  join(root, 'src-tauri/tauri.conf.json'),
].map((path) => ({ path: path.slice(root.length + 1), text: readFileSync(path, 'utf8') }));

function hits(pattern: RegExp): string[] {
  return sources.filter((f) => pattern.test(f.text)).map((f) => f.path);
}

describe('upstream Meetily leftovers', () => {
  test('no upstream URLs', () => {
    expect(hits(/zackriya|meetily\.ai|discord\.gg|x\.com\/meetilyai|reddit\.com\/r\/meetily|youtube\.com\/@meetily/i)).toEqual([]);
  });

  test('no hardcoded PostHog project key', () => {
    expect(hits(/phc_[A-Za-z0-9]{20,}/)).toEqual([]);
  });

  test('no hardcoded app version in the UI', () => {
    expect(hits(/['"`>\s]v?0\.5\.0\b/)).toEqual([]);
  });

  test('no old backend ports or upstream welcome text', () => {
    expect(hits(/localhost:5167|127\.0\.0\.1:8178|localhost:8178/)).toEqual([]);
    expect(hits(/Welcome to meetily!/)).toEqual([]);
  });
});

describe('privacy texts and icons match the fork', () => {
  const policy = readFileSync(join(root, '..', 'PRIVACY_POLICY.md'), 'utf8');

  test('the privacy policy describes the external STT and LLM services, not local models', () => {
    expect(policy).not.toMatch(/local Whisper|never transmitted|entirely on your device|Zackriya|meetily\.ai/i);
    expect(policy).toMatch(/speech-to-text \(STT\) service/i);
    expect(policy).toMatch(/LLM service/);
    expect(policy).toMatch(/PostHog project of the Meetily-Own maintainer/);
  });

  test('the UI makes no local-only privacy claims', () => {
    expect(hits(/never leave your machine|No cloud, no leaks|running models locally|private and local/i)).toEqual([]);
  });

  test('no upstream Meetily icon art is shipped', () => {
    // md5 of the upstream images that the fork replaced
    const upstream = new Set([
      '91c9f192be999b8773ab4e76e74bf24f', '2eebe39a4d34dd91bfe09bc1a3ff1a5c', 'bc6bed4bd15fedd895e2f7a03071dbe3',
      '712aaf74ed4d3d45b04abf6e73453515', 'ebbb1e5be70e06981974d61d2c52f4c5', '6216d3ffef5b24ee91e9a636017b5f7f',
      'c15ff5c31f6ff9f9f832d4b994b981db',
    ]);
    const images = ['public', 'src-tauri/icons'].flatMap((dir) =>
      readdirSync(join(root, dir)).filter((f) => /\.(png|icns|ico)$/.test(f)).map((f) => join(dir, f)));
    const shipped = images.filter((f) => upstream.has(createHash('md5').update(readFileSync(join(root, f))).digest('hex')));
    expect(shipped).toEqual([]);
  });
});

describe('release builds get the PostHog key', () => {
  // release.yml builds with build.yml; build-macos.yml is the manual build
  for (const name of ['build.yml', 'build-macos.yml']) {
    test(`${name} passes POSTHOG_API_KEY and POSTHOG_HOST from secrets`, () => {
      const wf = readFileSync(join(root, '..', '.github', 'workflows', name), 'utf8');
      expect(wf).toContain('POSTHOG_API_KEY: ${{ secrets.POSTHOG_API_KEY }}');
      expect(wf).toContain('POSTHOG_HOST: ${{ secrets.POSTHOG_HOST }}');
    });
  }
});
