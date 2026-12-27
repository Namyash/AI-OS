import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useRepeated } from './useRepeated';

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useRepeated', () => {
  it('asks at once, again after the time it was told, and not again after null', async () => {
    const delays = [100, 500, null];
    const ask = vi.fn(async () => delays.shift() ?? null);
    renderHook(() => useRepeated(ask));

    await advance(0);
    expect(ask).toHaveBeenCalledTimes(1);
    await advance(99);
    expect(ask).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(ask).toHaveBeenCalledTimes(2);
    await advance(500);
    expect(ask).toHaveBeenCalledTimes(3);
    await advance(60_000);
    expect(ask).toHaveBeenCalledTimes(3);
  });

  it('asks now when told to, and does not ask twice as often from then on', async () => {
    const ask = vi.fn(async () => 1_000);
    const { result } = renderHook(() => useRepeated(ask));
    await advance(300);
    await act(() => result.current());
    expect(ask).toHaveBeenCalledTimes(2);

    await advance(999);
    expect(ask).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(ask).toHaveBeenCalledTimes(3);
    await advance(3_000);
    expect(ask).toHaveBeenCalledTimes(6);
  });

  it('plans one next question when two are answered at the same time', async () => {
    const waiting: Array<() => void> = [];
    const ask = vi.fn(() => new Promise<number>((resolve) => waiting.push(() => resolve(1_000))));
    const { result } = renderHook(() => useRepeated(ask));
    void result.current();
    expect(ask).toHaveBeenCalledTimes(2);

    for (const answer of waiting.splice(0)) {
      answer();
    }
    await advance(1_000);
    expect(ask).toHaveBeenCalledTimes(3);
  });

  it('ends its signal and asks nothing more when the component goes away', async () => {
    const signals: AbortSignal[] = [];
    const ask = vi.fn(async (signal: AbortSignal) => {
      signals.push(signal);
      return 1_000;
    });
    const { result, unmount } = renderHook(() => useRepeated(ask));
    await advance(0);
    expect(signals[0]?.aborted).toBe(false);

    unmount();
    expect(signals[0]?.aborted).toBe(true);
    await advance(10_000);
    await act(() => result.current());
    expect(ask).toHaveBeenCalledTimes(1);
  });

  it('starts over with another question', async () => {
    const first = vi.fn(async () => 1_000);
    const second = vi.fn(async () => null);
    const { rerender } = renderHook(({ ask }) => useRepeated(ask), {
      initialProps: { ask: first as (signal: AbortSignal) => Promise<number | null> },
    });
    await advance(0);
    rerender({ ask: second });
    await advance(5_000);
    expect(first).toHaveBeenCalledTimes(1);
    expect(second).toHaveBeenCalledTimes(1);
  });
});
