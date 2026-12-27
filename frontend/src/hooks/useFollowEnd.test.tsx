import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useFollowEnd } from './useFollowEnd';

/** jsdom lays nothing out, so the test plays the browser: it sets the heights, scrolls, and says what has happened. */
class PlayedArea {
  readonly element = document.createElement('div');
  tell = () => {};

  constructor(content: number, room: number) {
    this.element.append(document.createElement('div'));
    Object.defineProperty(this.element, 'clientHeight', { value: room });
    this.grow(content);
    this.element.scrollTop = 0;
  }

  /** Its content gets this high. Nobody is told, as in a browser before it has laid out the page. */
  grow(content: number): void {
    Object.defineProperty(this.element, 'scrollHeight', { value: content, configurable: true });
  }

  /** How many pixels lie below what can be seen. */
  get below(): number {
    return this.element.scrollHeight - this.element.clientHeight - this.element.scrollTop;
  }

  scrollTo(below: number): void {
    this.element.scrollTop = this.element.scrollHeight - this.element.clientHeight - below;
    this.element.dispatchEvent(new Event('scroll'));
  }
}

let area: PlayedArea;

beforeEach(() => {
  area = new PlayedArea(1_000, 400);
  // What a browser does: it does not scroll further than the content goes.
  let top = 0;
  Object.defineProperty(area.element, 'scrollTop', {
    get: () => top,
    set: (value: number) => {
      top = Math.max(0, Math.min(value, area.element.scrollHeight - area.element.clientHeight));
    },
  });
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(tell: () => void) {
        area.tell = () => act(tell);
      }
      observe() {}
      disconnect() {
        area.tell = () => {};
      }
    },
  );
});

const start = (isShown = true) =>
  renderHook((shown) => useFollowEnd({ current: area.element }, shown), { initialProps: isShown });

describe('an area that follows its end', () => {
  it('begins at the end and stays there while its content grows', () => {
    start();
    area.tell();
    expect(area.below).toBe(0);
    area.grow(1_300);
    area.tell();
    expect(area.below).toBe(0);
  });

  it('leaves whoever scrolls up alone, however little that is', () => {
    const { result } = start();
    area.tell();
    area.scrollTo(3);
    expect(result.current.isFollowing()).toBe(false);
    area.grow(1_025);
    area.tell();
    expect(area.below).toBe(28);
  });

  it('follows again as soon as the person is back at the end, or nearly', () => {
    const { result } = start();
    area.tell();
    area.scrollTo(300);
    area.scrollTo(100);
    expect(result.current.isFollowing()).toBe(false);
    area.scrollTo(50); // the end, two lines ago
    expect(result.current.isFollowing()).toBe(true);
    area.grow(2_000);
    area.tell();
    expect(area.below).toBe(0);
  });

  it('is not misled when new words are there before the browser tells of the last step', () => {
    const { result } = start();
    area.tell();
    area.grow(1_200);
    area.scrollTo(200); // where it stood already
    expect(result.current.isFollowing()).toBe(true);
    area.tell();
    expect(area.below).toBe(0);
  });

  it('is not misled when the content gets shorter, which moves the view up as well', () => {
    const { result } = start();
    area.tell();
    area.grow(900);
    area.scrollTo(0);
    expect(result.current.isFollowing()).toBe(true);
  });

  it('goes to the end when it is told to, wherever it was', () => {
    const { result } = start();
    area.tell();
    area.scrollTo(300);
    act(() => result.current.follow());
    expect(area.below).toBe(0);
    area.grow(1_500);
    area.tell();
    expect(area.below).toBe(0);
  });

  it('begins anew with every area that comes on the page', () => {
    const { result, rerender } = start();
    area.tell();
    area.scrollTo(300);
    rerender(false);
    rerender(true);
    expect(result.current.isFollowing()).toBe(true);
  });
});
