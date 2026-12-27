import { describe, expect, it } from 'vitest';
import { formatSize } from './formatSize';

describe('formatSize', () => {
  it.each([
    [64 * 1024 ** 3, '64.0 GiB'],
    [1.5 * 1024 ** 3, '1.5 GiB'],
    [512 * 1024 ** 2, '512 MiB'],
    [1, '1 MiB'],
  ])('%d bytes is %s', (bytes, text) => {
    expect(formatSize(bytes)).toBe(text);
  });
});
