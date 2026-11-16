import { useState } from 'react';

/**
 * Runs one action at a time for a button: `busy` while it runs, and `problem` (the given sentence) if it throws.
 * The sentence is chosen by the caller because only the caller knows what the user was trying to do.
 */
export function useAttempt() {
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  const run = async (action: () => Promise<void>, failure: string): Promise<void> => {
    setBusy(true);
    setProblem(null);
    try {
      await action();
    } catch {
      setProblem(failure);
    } finally {
      setBusy(false);
    }
  };

  return { busy, problem, run };
}
