// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** Rules of the layout that jsdom cannot check, because it lays nothing out. They are read from the style sheets. */
const src = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');

const rules = readdirSync(src, { recursive: true, encoding: 'utf8' })
  .filter((file) => file.endsWith('.css'))
  .flatMap((file) =>
    [
      ...readFileSync(join(src, file), 'utf8')
        .replaceAll(/\/\*[\s\S]*?\*\//g, '')
        .matchAll(/([^{}]+)\{([^{}]*)\}/g),
    ].map(([, selector = '', body = '']) => ({ selector: selector.trim(), body })),
  );

describe('the target has no graphics card, so the processor draws every frame', () => {
  it('and nothing moves by itself', () => {
    const moving = rules.filter(({ body }) => /(^|[\s;])(animation|transition)(-[a-z]+)?:/.test(body));

    expect(moving.map(({ selector }) => selector)).toEqual([]);
  });
});

describe('an area that scrolls', () => {
  const scrolling = rules.filter(({ body }) => /overflow(-[xy])?:\s*(auto|scroll)/.test(body));

  it('is found in the style sheets', () => {
    expect(scrolling.map(({ selector }) => selector)).toContain('.install');
  });

  it('holds what is placed absolutely in it, so hidden text cannot give the page a second scrollbar', () => {
    const open = scrolling.filter(({ body }) => !/position:\s*(relative|absolute|fixed|sticky)/.test(body));

    expect(open.map(({ selector }) => selector)).toEqual([]);
  });
});

describe('the words of another program, which may be longer than the line', () => {
  it('are broken anywhere, or they would push the page wider than the screen', () => {
    const detail = rules.find(({ selector }) => selector === '.install-note__detail');

    expect(detail?.body).toMatch(/overflow-wrap:\s*anywhere/);
  });
});
