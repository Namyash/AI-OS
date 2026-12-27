import { act, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ScrollArea } from './ScrollArea';

/** jsdom lays nothing out, so the test plays the browser: it sets the heights and says that they have changed. */
class PlayedObserver {
  static all: PlayedObserver[] = [];
  readonly observed: Element[] = [];
  disconnected = false;
  constructor(readonly tell: () => void) {
    PlayedObserver.all.push(this);
  }
  observe(element: Element) {
    this.observed.push(element);
  }
  disconnect() {
    this.disconnected = true;
  }
}

function changeHeights(area: HTMLElement, needed: number, there: number): void {
  Object.defineProperty(area, 'scrollHeight', { value: needed, configurable: true });
  Object.defineProperty(area, 'clientHeight', { value: there, configurable: true });
  act(() => PlayedObserver.all.at(-1)?.tell());
}

describe('the scrolling area of a pane', () => {
  beforeEach(() => {
    PlayedObserver.all = [];
    vi.stubGlobal('ResizeObserver', PlayedObserver);
  });

  it('says when it holds more than it can show, and when it no longer does', () => {
    render(
      <ScrollArea>
        <p>A list</p>
      </ScrollArea>,
    );
    const area = screen.getByText('A list').closest('.sheet__scroll') as HTMLElement;

    changeHeights(area, 500, 500);
    expect(area).not.toHaveAttribute('data-overflows');
    changeHeights(area, 501, 500);
    expect(area).toHaveAttribute('data-overflows');
    changeHeights(area, 300, 500);
    expect(area).not.toHaveAttribute('data-overflows');
  });

  it('can be scrolled with the keyboard when nothing in it takes the focus, and says then what it holds', () => {
    const { rerender } = render(<ScrollArea label="Messages">Hello</ScrollArea>);
    const area = screen.getByRole('region', { name: 'Messages' });
    expect(area).toHaveClass('sheet__scroll');
    expect(area).toHaveAttribute('tabindex', '0');

    rerender(<ScrollArea>Hello</ScrollArea>);
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(area).not.toHaveAttribute('tabindex');
  });

  it('hands out the element that scrolls to whoever has to move it', () => {
    const area = createRef<HTMLDivElement>();
    render(<ScrollArea area={area}>Hello</ScrollArea>);
    expect(area.current).toHaveClass('sheet__scroll');
    changeHeights(area.current as HTMLElement, 501, 500);
    expect(area.current).toHaveAttribute('data-overflows');
  });

  it('watches both the room it has and the room its content needs, and stops when it is gone', () => {
    const { unmount } = render(
      <ScrollArea>
        <p>A list</p>
      </ScrollArea>,
    );
    const area = screen.getByText('A list').closest('.sheet__scroll');
    const [observer] = PlayedObserver.all;

    expect(observer?.observed).toEqual([area, area?.firstElementChild]);
    unmount();
    expect(observer?.disconnected).toBe(true);
  });
});
