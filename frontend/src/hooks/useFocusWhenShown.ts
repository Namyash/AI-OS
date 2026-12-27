import { type RefObject, useEffect, useRef } from 'react';

/**
 * Gives an element the focus when it is first shown, and brings it into view unless told not to. For what replaces the
 * control that had the focus: without this the focus would be nowhere, and a screen reader would not say that anything
 * new is there. The element needs `tabIndex={-1}` (focusable by script, not part of the tab order).
 *
 * For something that can also appear by itself, while the person is doing something else: `wanted: false` leaves the focus
 * where it is, and `onlyIfLost` takes it only when it is nowhere.
 */
export function useFocusWhenShown<T extends HTMLElement>({
  preventScroll = false,
  wanted = true,
  onlyIfLost = false,
}: FocusOptions & { wanted?: boolean; onlyIfLost?: boolean } = {}): RefObject<T | null> {
  const element = useRef<T>(null);
  const atFirst = useRef({ wanted, onlyIfLost });
  useEffect(() => {
    const { wanted, onlyIfLost } = atFirst.current;
    if (wanted && !(onlyIfLost && document.activeElement !== document.body)) {
      element.current?.focus({ preventScroll });
    }
  }, [preventScroll]);
  return element;
}
