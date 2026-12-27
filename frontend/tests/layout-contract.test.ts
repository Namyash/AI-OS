// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** Rules of the layout that jsdom cannot check, because it lays nothing out. They are read from the style sheets. */
const src = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');

interface Rule {
  selector: string;
  body: string;
  /** The @media or @keyframes the rule is in, outermost first. */
  inside: string[];
}

function rulesOf(sheet: string): Rule[] {
  const rules: Rule[] = [];
  const open: string[] = [];
  let text = '';
  for (const character of sheet.replaceAll(/\/\*[\s\S]*?\*\//g, '')) {
    if (character === '{') {
      open.push(text.trim());
      text = '';
    } else if (character === '}') {
      const selector = open.pop() ?? '';
      if (text.trim() !== '') {
        rules.push({ selector, body: text, inside: [...open] });
      }
      text = '';
    } else {
      text += character;
    }
  }
  return rules;
}

const sheets = readdirSync(src, { recursive: true, encoding: 'utf8' })
  .filter((file) => file.endsWith('.css'))
  .map((file) => readFileSync(join(src, file), 'utf8'));
const rules = sheets.flatMap(rulesOf);

describe('the target has no graphics card, so the processor draws every frame', () => {
  const moving = rules.filter(({ body }) => /(^|[\s;])(animation|transition)(-[a-z]+)?:/.test(body));

  it('so what moves answers the person: it is short, ends, and is not there for those who want no motion', () => {
    expect(moving.map(({ selector }) => selector).sort()).toEqual(['.button']);
    for (const { selector, body, inside } of moving) {
      expect(inside, selector).toEqual(['@media (prefers-reduced-motion: no-preference)']);
      expect(body, selector).not.toMatch(/infinite|alternate/);
      const times = [...body.matchAll(/\b(\d+)ms\b/g)].map(([, time]) => Number(time));
      expect(times.length, selector).toBeGreaterThan(0);
      expect(Math.max(...times), selector).toBeLessThanOrEqual(300);
    }
  });

  it('so no filter is computed over a pane: it shows pictures that were blurred in advance', () => {
    const filtered = rules.filter(({ body }) => /backdrop-filter|blur\(|url\("?#/.test(body));

    expect(filtered.map(({ selector }) => selector)).toEqual([]);
  });

  it('so all pages of the wizard have one size: a pane of another size would have to be drawn while the installer works', () => {
    expect(rules.find(({ selector }) => selector === '.sheet:has(.page)')?.body).toMatch(/min-height:\s*min\(100%/);
  });

  it('and an area fades at its edges only where there is something to scroll', () => {
    const masked = rules.filter(({ selector, body }) => /mask(-image)?:/.test(body) && !selector.startsWith('.glass'));

    expect(masked.map(({ selector }) => selector)).toEqual(['.sheet__scroll[data-overflows]']);
  });

  it('and what stands on a pane has a layer of its own, or each change of it would draw the glass again', () => {
    expect(rules.find(({ selector }) => selector === '.glass > *')?.body).toMatch(/will-change:\s*transform/);
  });

  it('and a new word of an answer has nothing laid out again but its own message', () => {
    const contained = (name: string) =>
      /contain:\s*(\w+)/.exec(rules.find(({ selector }) => selector === name)?.body ?? '');

    expect(contained('.conversation .sheet__scroll')?.[1]).toBe('strict');
    expect(contained('.message')?.[1]).toBe('content');
    // Which is only right as long as the pane has the same size whatever stands on it.
    expect(rules.find(({ selector }) => selector === '.conversation > .sheet')?.body).toMatch(/flex:\s*1 1 0;/);
  });
});

describe('the rim of a pane shows the bare picture, on which nothing is sure to be readable', () => {
  const rem = (body: string, name: string) => Number(new RegExp(`--${name}:\\s*([\\d.]+)rem`).exec(body)?.[1]);
  const roots = rules.filter(({ selector, body }) => selector === ':root' && body.includes('--sheet-padding'));

  it('so the text of a page begins after it, on every size of screen', () => {
    expect(roots.length).toBeGreaterThan(1);
    for (const { body, inside } of roots) {
      expect(rem(body, 'rim'), inside.join()).toBeLessThan(rem(body, 'sheet-padding'));
    }
  });

  it('so whatever lies directly on glass keeps as much distance from its edge as the rim is wide', () => {
    const own = ['.sheet__scroll', '.app-header', '.status-bar', '.composer'];
    const bodies = own.map((name) => rules.find(({ selector }) => selector === name)?.body ?? '');

    expect(bodies.filter((body) => !/(margin|padding):\s*var\(--rim\)/.test(body))).toEqual([]);
    const last = rules.find(({ selector }) => selector === '.sheet__scroll:last-child')?.body;
    expect(last).toMatch(/margin-bottom:\s*var\(--rim\)/);
  });
});

describe('strong contrast turns the edge of a well into the colour of the text', () => {
  it('so no surface is filled with it: what is empty would look full', () => {
    const filled = rules.filter(({ body }) => /background(-color)?:[^;]*--well-edge/.test(body));

    expect(filled.map(({ selector }) => selector)).toEqual([]);
  });
});

describe('an area that scrolls', () => {
  const scrolling = rules.filter(({ body }) => /overflow(-[xy])?:\s*(auto|scroll)/.test(body));

  it('is found in the style sheets', () => {
    expect(scrolling.map(({ selector }) => selector).sort()).toEqual(['.sheet__scroll']);
  });

  it('holds what is placed absolutely in it, so hidden text cannot give the page a second scrollbar', () => {
    const open = scrolling.filter(({ body }) => !/position:\s*(relative|absolute|fixed|sticky)/.test(body));

    expect(open.map(({ selector }) => selector)).toEqual([]);
  });
});

describe('the words of another program, which may be longer than the line', () => {
  it.each([
    ['why something went wrong', '.note__detail'],
    ['a message', '.message__text > p'],
    ['code in a message', '.message__code'],
    ['the name of the model in the heading', '.empty-state__heading'],
    ['the title of a conversation', '.earlier__about > p'],
  ])('are broken anywhere, or they would push the page wider than the screen: %s', (_name, name) => {
    expect(rules.find(({ selector }) => selector === name)?.body).toMatch(/overflow-wrap:\s*anywhere/);
  });

  it('keep the breaks and the spaces that a message has', () => {
    for (const name of ['.message__text > p', '.message__code']) {
      expect(rules.find(({ selector }) => selector === name)?.body, name).toMatch(/white-space:\s*pre-wrap/);
    }
  });
});
