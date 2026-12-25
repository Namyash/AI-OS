import { type RefObject, useEffect, useRef } from 'react';

/**
 * Gives an element the focus when it is first shown, and brings it into view unless told not to. For what replaces the
 * control that had the focus: without this the focus would be nowhere, and a screen reader would not say that anything
 * new is there. The element needs `tabIndex={-1}` (focusable by script, not part of the tab order).
 */
export function useFocusWhenShown<T extends HTMLElement>({
  preventScroll = false,
}: FocusOptions = {}): RefObject<T | null> {
  const element = useRef<T>(null);
  useEffect(() => {
    element.current?.focus({ preventScroll });
  }, [preventScroll]);
  return element;
}
