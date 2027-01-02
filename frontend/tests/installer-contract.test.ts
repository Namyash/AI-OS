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
