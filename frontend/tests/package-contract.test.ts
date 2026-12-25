import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * The install must work with the Node and npm that the target image ships, because `.npmrc` sets `engine-strict`
 * and a failed engine check aborts `npm ci`.
 */
const root = join(dirname(fileURLToPath(import.meta.url)), '..');

function readJson(name: string): Record<string, unknown> {
  return JSON.parse(readFileSync(join(root, name), 'utf8')) as Record<string, unknown>;
}

type Version = [major: number, minor: number, patch: number];

/** `^1.2.3`, `>=1.2`, `1`: the forms npm ranges in this lock file are made of. Any other form is an error, not a "yes". */
function parseComparator(comparator: string): { open: boolean; from: Version } {
  const [, sign, major, minor = 0, patch = 0] = /^(\^|>=)?v?(\d+)(?:\.(\d+))?(?:\.(\d+))?$/.exec(comparator) ?? [];
  if (major === undefined) {
    throw new Error(`cannot read the version range "${comparator}"`);
  }
  return { open: sign === '>=', from: [Number(major), Number(minor), Number(patch)] };
}

function comparatorsOf(range: string): ReturnType<typeof parseComparator>[][] {
  return range.split('||').map((part) =>
    part
      .trim()
      .replace(/(\^|>=)\s+/g, '$1')
      .split(/\s+/)
      .map(parseComparator),
  );
}

function accepts(range: string, version: Version): boolean {
  return comparatorsOf(range).some((part) =>
    part.every(({ open, from }) => {
      const difference = version.map((number, index) => number - (from[index] ?? 0)).find((step) => step !== 0) ?? 0;
      return difference >= 0 && (open || version[0] === from[0]);
    }),
  );
}

describe('package.json engines', () => {
  const { engines } = readJson('package.json') as { engines?: Record<string, string> };
  const oldestSupported = comparatorsOf(engines?.node ?? '').flatMap((part) => part.map(({ from }) => from));

  it.each(oldestSupported)('name Node %i.%i.%i, which every package of the lock file accepts', (...version) => {
    const { packages } = readJson('package-lock.json') as {
      packages: Record<string, { engines?: { node?: string }; optional?: boolean }>;
    };
    const refused = Object.entries(packages).filter(
      ([path, { engines: needs, optional }]) =>
        path !== '' && !optional && needs?.node !== undefined && !accepts(needs.node, version),
    );
    expect(refused.map(([path, { engines: needs }]) => `${path} needs ${needs?.node}`)).toEqual([]);
  });

  it('include the Node of the image, Debian 13', () => {
    expect(accepts(engines?.node ?? '', [20, 19, 2])).toBe(true);
  });

  it('name no npm version: the npm that ships with the supported Node must be able to install this project', () => {
    // Debian 13 packages Node 20 with npm 9, and nothing here needs npm 10 (the lockfile format is readable by npm 9).
    // A bound would make `npm ci` fail on that image with EBADENGINE although the install, tests and build work.
    expect(engines).not.toHaveProperty('npm');
  });
});

describe('package-lock.json', () => {
  it('records the same engines as package.json, so the two cannot disagree about what is supported', () => {
    const lock = readJson('package-lock.json') as { packages: Record<string, { engines?: unknown }> };

    expect(lock.packages['']?.engines).toEqual(readJson('package.json').engines);
  });
});
