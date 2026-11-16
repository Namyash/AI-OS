import { type ReactNode, useEffect, useRef } from 'react';

/**
 * The heading of a step. A step appearing is a page change as far as a keyboard or screen-reader user is concerned, so
 * the heading takes focus when it is first shown (it has `tabindex="-1"`: focusable by script, not part of the tab order).
 */
export function StepHeading({ id, children }: { id: string; children: ReactNode }) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    heading.current?.focus();
  }, []);
  return (
    <h2 id={id} ref={heading} className="install-step__heading" tabIndex={-1}>
      {children}
    </h2>
  );
}
