import { useCallback, useEffect, useRef } from 'react';

/**
 * Asks a question at once, and again after as many milliseconds as `ask` returns; `null` means not again by itself. The
 * returned function asks now, whatever was planned.
 *
 * `ask` deals with its own failures. Its signal ends when the component goes away; a new `ask` starts over (so it has to
 * be the same function as long as the question is the same: `useCallback`).
 */
export function useRepeated(ask: (signal: AbortSignal) => Promise<number | null>): () => Promise<void> {
  const askNow = useRef<() => Promise<void>>(() => Promise.resolve());

  useEffect(() => {
    const lifetime = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const run = async (): Promise<void> => {
      clearTimeout(timer);
      const delay = await ask(lifetime.signal);
      if (delay !== null && !lifetime.signal.aborted) {
        clearTimeout(timer); // of another question that was answered in the meantime
        timer = setTimeout(run, delay);
      }
    };

    askNow.current = run;
    void run();
    return () => {
      lifetime.abort();
      clearTimeout(timer);
      askNow.current = () => Promise.resolve();
    };
  }, [ask]);

  return useCallback(() => askNow.current(), []);
}
