import type { ReactNode } from 'react';
import { useFocusWhenShown } from './useFocusWhenShown';

/**
 * The heading of a step. A step appearing is a page change as far as a keyboard or screen-reader user is concerned, so
 * the heading takes focus when it is first shown.
 */
export function StepHeading({ id, children }: { id: string; children: ReactNode }) {
  const heading = useFocusWhenShown<HTMLHeadingElement>();
  return (
    <h2 id={id} ref={heading} className="install-step__heading" tabIndex={-1}>
      {children}
    </h2>
  );
}
