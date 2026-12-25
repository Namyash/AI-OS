import { act, render, screen } from '@testing-library/react';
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
