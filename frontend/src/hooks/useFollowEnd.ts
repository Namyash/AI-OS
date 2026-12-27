import { type RefObject, useCallback, useLayoutEffect, useRef } from 'react';

/**
 * Whoever scrolls down and comes so close to the end is there again: about three lines. New ones can come while the browser
 * is still on its way to where the end was, for example after the key "End".
 */
const NEARLY_PX = 80;

export interface FollowEnd {
  /** Goes to the end, and stays there while more comes. */
  follow: () => void;
  isFollowing: () => boolean;
}

/**
 * Keeps an area that scrolls (components/ScrollArea.tsx) at its end while its content grows, as long as the person is
 * there. Whoever scrolls up is left alone, from the first pixel, until they are back at the end. `isShown`: whether the
 * area is on the page.
 */
export function useFollowEnd(area: RefObject<HTMLElement | null>, isShown: boolean): FollowEnd {
  const following = useRef(true);
  /** Where the area stood when it was last looked at, to know which way it went since. */
  const place = useRef(0);

  const toEnd = useCallback(() => {
    const element = area.current;
    if (following.current && element !== null) {
      element.scrollTop = element.scrollHeight;
      place.current = element.scrollTop;
    }
  }, [area]);

  // Before the first picture, or the beginning of a long conversation would flash up.
  useLayoutEffect(() => {
    const element = area.current;
    const content = element?.firstElementChild;
    if (!isShown || element === null || content == null) {
      return;
    }
    following.current = true;
    place.current = element.scrollTop;
    const look = () => {
      const below = element.scrollHeight - element.clientHeight - element.scrollTop;
      const wentUp = element.scrollTop < place.current;
      place.current = element.scrollTop;
      if (wentUp) {
        following.current = below <= 1; // still at the end: the content has become shorter
      } else if (below < NEARLY_PX) {
        following.current = true;
      }
      // Otherwise nobody has left the end: the browser tells of a step late, and there can be new words by then.
    };
    // Told of every change of size, whatever its reason: more words, the window, the message box growing.
    const observer = new ResizeObserver(toEnd);
    observer.observe(element);
    observer.observe(content);
    element.addEventListener('scroll', look, { passive: true });
    return () => {
      observer.disconnect();
      element.removeEventListener('scroll', look);
    };
  }, [area, isShown, toEnd]);

  const follow = useCallback(() => {
    following.current = true;
    toEnd();
  }, [toEnd]);
  const isFollowing = useCallback(() => following.current, []);

  return { follow, isFollowing };
}
