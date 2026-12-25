// @vitest-environment node
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { readPng } from './support/png';

/**
 * WCAG AA on glass. What is behind a text here is not one colour but a picture seen through a tint, so every text colour is
 * laid on every spot of that picture, under the thinnest and the thickest tint, for both themes.
 */
const styles = join(dirname(fileURLToPath(import.meta.url)), '..', 'src', 'styles');
const css = readFileSync(join(styles, 'tokens.css'), 'utf8').replaceAll(/\/\*[\s\S]*?\*\//g, '');

type Colour = { rgb: [number, number, number]; alpha: number };
type Tokens = Map<string, string>;

function tokensIn(block: string): Tokens {
  return new Map(
    [...block.matchAll(/--([\w-]+):\s*([^;]+);/g)].map(([, name = '', value = '']) => [name, value.trim()]),
  );
}

const rootBlocks = [...css.matchAll(/(@media[^{]*\{\s*)?:root\s*\{([^}]*)\}/g)];
const light = tokensIn(rootBlocks.find(([, media]) => media === undefined)?.[2] ?? '');
const dark = tokensIn(rootBlocks.find(([, media]) => media?.includes('prefers-color-scheme: dark'))?.[2] ?? '');
const themes = { light, dark: new Map([...light, ...dark]) };

function colour(tokens: Tokens, name: string): Colour {
  const value = tokens.get(name);
  const hex = /^#([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(value ?? '');
  if (hex) {
    return { rgb: hex.slice(1).map((part) => Number.parseInt(part, 16)) as Colour['rgb'], alpha: 1 };
  }
  const mixed = /^rgb\((\d+) (\d+) (\d+) \/ (\d+)%\)$/.exec(value ?? '');
  if (mixed) {
    const [red = 0, green = 0, blue = 0, percent = 0] = mixed.slice(1).map(Number);
    return { rgb: [red, green, blue], alpha: percent / 100 };
  }
  throw new Error(`--${name} is not a colour this test can read: ${value}`);
}

function over(top: Colour, below: Colour['rgb']): Colour['rgb'] {
  return below.map((value, index) => (top.rgb[index] ?? 0) * top.alpha + value * (1 - top.alpha)) as Colour['rgb'];
}

function luminance(rgb: Colour['rgb']): number {
  const [red, green, blue] = rgb.map((value) => {
    const part = value / 255;
    return part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4;
  }) as Colour['rgb'];
  return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
}

function contrast(one: number, other: number): number {
  return (Math.max(one, other) + 0.05) / (Math.min(one, other) + 0.05);
}

/** The darkest and the lightest spot of the picture under these layers: the worst for a text is one of the two. */
function extremes(tokens: Tokens, layers: Colour[]): number[] {
  const file = /"([^"]+)"/.exec(tokens.get('wallpaper-soft') ?? '')?.[1] ?? '';
  const { rgb } = readPng(readFileSync(join(styles, file)));
  let [least, most] = [Number.POSITIVE_INFINITY, 0];
  for (let at = 0; at < rgb.length; at += 3) {
    const spot = [rgb[at], rgb[at + 1], rgb[at + 2]] as Colour['rgb'];
    const seen = luminance(layers.reduce((below, layer) => over(layer, below), spot));
    least = Math.min(least, seen);
    most = Math.max(most, seen);
  }
  return [least, most];
}

const TEXT = 4.5;
const SHAPE = 3; // outlines, marks, the focus ring

it('has a dark theme of its own, or the light one would be checked twice', () => {
  for (const name of ['ink', 'tint-from', 'wallpaper-soft']) {
    expect(themes.dark.get(name), name).not.toBe(themes.light.get(name));
  }
});

describe.each(Object.entries(themes))('%s glass can be read everywhere', (_theme, tokens) => {
  const tints = [colour(tokens, 'tint-from'), colour(tokens, 'tint-to')];
  const surfaces = {
    'a pane': tints.flatMap((tint) => extremes(tokens, [tint])),
    'a well on a pane': tints.flatMap((tint) => extremes(tokens, [tint, colour(tokens, 'well')])),
    'a pane without transparency': [luminance(colour(tokens, 'solid').rgb)],
  };

  it('has a picture whose spots differ, so this looks at something', () => {
    const [least = 0, most = 0] = extremes(tokens, []);
    expect(contrast(least, most)).toBeGreaterThan(1.5);
  });

  describe.each(Object.entries(surfaces))('on %s', (_surface, seen) => {
    it.each([
      ['ink', TEXT],
      ['ink-muted', TEXT],
      ['danger', TEXT],
      ['attention', SHAPE],
      ['control-edge', SHAPE],
      ['accent', SHAPE],
      ['focus', SHAPE],
    ])('--%s has at least %d:1', (name, least) => {
      const own = luminance(colour(tokens, name).rgb);
      expect(Math.min(...seen.map((spot) => contrast(own, spot)))).toBeGreaterThanOrEqual(least);
    });
  });

  it.each([
    ['on-accent', 'accent'],
    ['on-accent', 'accent-bright'],
    ['on-danger', 'danger'],
    ['on-danger', 'danger-bright'],
  ])('--%s can be read on a button of --%s', (text, button) => {
    const values = [text, button].map((name) => luminance(colour(tokens, name).rgb)) as [number, number];
    expect(contrast(...values)).toBeGreaterThanOrEqual(TEXT);
  });
});
