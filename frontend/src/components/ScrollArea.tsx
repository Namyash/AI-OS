import { type ReactNode, type RefObject, useEffect, useRef } from 'react';

interface ScrollAreaProps {
  children: ReactNode;
  /** The element that scrolls, for whoever has to look where it stands or to move it. */
  area?: RefObject<HTMLDivElement | null>;
  /**
   * What the area holds, when nothing in it can take the focus. The area then takes it itself: otherwise it could not be
   * scrolled with the keyboard.
   */
  label?: string;
}

/**
 * What a pane holds: the content scrolls when it is more than fits, and the glass around it stays (App.css, `.sheet__scroll`).
 * `data-overflows` says when it is more. Only then does it fade out at its edges, because the browser has to blend a faded
 * area anew for every change in it: on the installation page that cost seconds while the installer kept the processor busy.
 */
export function ScrollArea({ children, area: given, label }: ScrollAreaProps) {
  const own = useRef<HTMLDivElement>(null);
  const area = given ?? own;
  const content = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const [outer, inner] = [area.current, content.current];
    if (outer === null || inner === null) {
      return;
    }
    // Told of every change of size, whatever its reason: another content, the window, the typeface arriving.
    const observer = new ResizeObserver(() => {
      outer.toggleAttribute('data-overflows', outer.scrollHeight > outer.clientHeight);
    });
    observer.observe(outer);
    observer.observe(inner);
    return () => observer.disconnect();
  }, [area]);

  const region = label === undefined ? {} : { role: 'region', 'aria-label': label, tabIndex: 0 };
  return (
    <div ref={area} className="sheet__scroll" {...region}>
      <div ref={content}>{children}</div>
    </div>
  );
}
