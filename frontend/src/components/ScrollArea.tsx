import { type ReactNode, useEffect, useRef } from 'react';

/**
 * What a pane holds: the content scrolls when it is more than fits, and the glass around it stays (App.css, `.sheet__scroll`).
 * `data-overflows` says when it is more. Only then does it fade out at its edges, because the browser has to blend a faded
 * area anew for every change in it: on the installation page that cost seconds while the installer kept the processor busy.
 */
export function ScrollArea({ children }: { children: ReactNode }) {
  const area = useRef<HTMLDivElement>(null);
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
  }, []);

  return (
    <div ref={area} className="sheet__scroll">
      <div ref={content}>{children}</div>
    </div>
  );
}
