// @vitest-environment node
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** What the page of the models takes for granted about the backend and its two services, read from their own source. */
const repository = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const source = (...path: string[]) => readFileSync(join(repository, ...path), 'utf8');
const words = (text: string | undefined) => [...(text ?? '').matchAll(/['"]([a-z ]+)['"]/g)].map((match) => match[1]);

describe('the page and the backend agree', () => {
  const page = source('frontend', 'src', 'services', 'models.ts');
  const backend = source('backend', 'api', 'models.py');

  it('on the words for whether a model fits', () => {
    const theirs = words(/type Fit = Literal\[(.*)\]/.exec(backend)?.[1]);
    expect(theirs).toHaveLength(3);
    expect(words(/const FITS[^=]*= \[(.*)\]/.exec(page)?.[1])).toEqual(theirs);
  });

  it('on the phases of an import', () => {
    const theirs = words(/phase: Literal\[(.*)\]/.exec(backend)?.[1]);
    expect(theirs).toHaveLength(5);
    expect(words(/const PHASES[^=]*= \[(.*)\]/.exec(page)?.[1])).toEqual(theirs);
  });

  it.each([
    ['the models', 'models.ts', /MODELS_TIMEOUT_MS = ([\d_]+)/],
    ['the downloads', 'downloads.ts', /DOWNLOADS_TIMEOUT_MS = ([\d_]+)/],
  ])(
    'that the page waits longer for %s than the backend, so an answer on its way is not thrown away',
    (_name, file, limit) => {
      const waits = Number(/^DEFAULT_TIMEOUT_SECONDS = ([\d.]+)/m.exec(source('backend', 'core', 'helper.py'))?.[1]);
      const patience = Number(limit.exec(source('frontend', 'src', 'services', file))?.[1]?.replaceAll('_', ''));
      expect(waits).toBeGreaterThan(0);
      expect(patience).toBeGreaterThan(waits * 1_000);
    },
  );
});

describe('the page and the backend agree about downloads', () => {
  const backend = source('backend', 'api', 'downloads.py');

  it('on their phases', () => {
    const theirs = words(/phase: Literal\[(.*)\]/.exec(backend)?.[1]);
    expect(theirs).toHaveLength(5);
    const ours = /const PHASES[^=]*= \[(.*)\]/.exec(source('frontend', 'src', 'services', 'downloads.ts'))?.[1];
    expect(words(ours)).toEqual(theirs);
  });

  it('on how many letters one can search for', () => {
    const theirs = /words: str = Field\(max_length=(\d+)\)/.exec(backend)?.[1];
    expect(theirs).toBeDefined();
    const field = /maxLength=\{(\d+)\}/.exec(source('frontend', 'src', 'features', 'model', 'InternetSection.tsx'));
    expect(field?.[1]).toBe(theirs);
  });

  it('on the one reason after which a download can go on', () => {
    expect(source('frontend', 'src', 'features', 'model', 'DownloadNews.tsx')).toContain("'no-connection'");
    expect(source('model_runtime', 'downloads', 'internet.py')).toMatch(/^NO_CONNECTION, .* = "no-connection", /m);
  });
});

describe('the reasons of the store', () => {
  it('the page looks at only one of them, and that one exists', () => {
    expect(source('frontend', 'src', 'features', 'model', 'DiscSection.tsx')).toContain("'no-disc'");
    expect(source('model_runtime', 'store', 'drives.py')).toContain('DiscError("no-disc"');
  });
});
