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

  it.each(['Model', 'Tasks', 'Importing'])('on what there is to know about a model: %s', (name) => {
    const theirs = new RegExp(`class ${name}\\(BaseModel\\):\\n([^]*?)\\n\\n\\n`).exec(backend)?.[1] ?? '';
    const ours = new RegExp(`export interface ${name} {\\n([^]*?)\\n}`).exec(page)?.[1] ?? '';
    const fields = (text: string, field: RegExp) => [...text.matchAll(field)].map((match) => match[1]);
    const sent = fields(theirs, /^ {4}(\w+): /gm);
    expect(sent.length).toBeGreaterThan(2);
    // Of an import the page does not need the reason: it shows the sentence.
    expect(fields(ours, /^ {2}(\w+)\??: /gm)).toEqual(
      sent.filter((field) => name !== 'Importing' || field !== 'reason'),
    );
  });

  it('on the phases of an import', () => {
    const theirs = words(/phase: Literal\[(.*)\]/.exec(backend)?.[1]);
    expect(theirs).toHaveLength(5);
    expect(words(/const PHASES[^=]*= \[(.*)\]/.exec(page)?.[1])).toEqual(theirs);
  });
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
