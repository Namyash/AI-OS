import { type RefObject, useEffect, useRef } from 'react';

/**
 * Brings an element into sight whenever `shown` changes: the person has asked for something that appears in it, and below the
 * edge of the page they would not see that it has come. When they have gone on to something else, the page stays where it is.
 */
export function useInSight<T extends HTMLElement>(shown: unknown): RefObject<T | null> {
  const element = useRef<T>(null);
  useEffect(() => {
    if (shown && element.current?.contains(document.activeElement)) {
      element.current.scrollIntoView({ block: 'nearest' });
    }
  }, [shown]);
  return element;
}
