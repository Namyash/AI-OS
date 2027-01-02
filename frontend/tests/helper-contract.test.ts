// @vitest-environment node
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';

/** The two limits for a question to a helper (the installer, the model store, the downloads), read from their own source. */
const repository = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

function numberIn(path: string[], pattern: RegExp): number {
  const value = Number(pattern.exec(readFileSync(join(repository, ...path), 'utf8'))?.[1]?.replaceAll('_', ''));
  expect(value, `${path.join('/')} no longer has ${pattern}`).toBeGreaterThan(0);
  return value;
}

it('waits longer for a helper than the backend does, so an answer on its way is not thrown away', () => {
  const backend = numberIn(['backend', 'core', 'helper.py'], /^DEFAULT_TIMEOUT_SECONDS = ([\d.]+)$/m);
  const page = numberIn(
    ['frontend', 'src', 'services', 'api-client.ts'],
    /^export const HELPER_TIMEOUT_MS = ([\d_]+);$/m,
  );
  expect(page).toBeGreaterThan(backend * 1_000);
});
