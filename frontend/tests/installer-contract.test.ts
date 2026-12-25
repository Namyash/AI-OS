// @vitest-environment node
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { stepLabel } from '../src/features/install/wording';

/**
 * The wizard needs no change for a step the installer adds later (it shows the step's name as words), but a step that exists
 * today should read like the others. The names come from the installer's own source.
 */
const repository = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const engine = join(repository, 'installer', 'engine.py');

describe('the steps of the installer', () => {
  const names = [...readFileSync(engine, 'utf8').matchAll(/\bStep\("([a-z-]+)"/g)].map((match) => match[1] ?? '');

  it('are found in its source', () => {
    expect(names).toContain('luks-format');
    expect(names.length).toBeGreaterThan(20);
  });

  it('each have words of their own on the progress page', () => {
    const plainRendering = (name: string) => `${name.charAt(0).toUpperCase()}${name.slice(1)}`.replaceAll('-', ' ');

    expect([...names, 'rollback'].filter((name) => stepLabel(name) === plainRendering(name))).toEqual([]);
  });
});

describe('the time the installer may take', () => {
  function numberIn(path: string[], pattern: RegExp): number {
    const value = Number(pattern.exec(readFileSync(join(repository, ...path), 'utf8'))?.[1]?.replaceAll('_', ''));
    expect(value, `${path.join('/')} no longer has ${pattern}`).toBeGreaterThan(0);
    return value;
  }

  it('is shorter for the backend than for the page, so an answer on its way is not thrown away', () => {
    const backend = numberIn(['backend', 'core', 'install_helper.py'], /^DEFAULT_TIMEOUT_SECONDS = ([\d.]+)/m);
    const page = numberIn(
      ['frontend', 'src', 'services', 'install.ts'],
      /^export const INSTALL_TIMEOUT_MS = ([\d_]+)/m,
    );

    expect(page).toBeGreaterThan(backend * 1_000);
  });
});
