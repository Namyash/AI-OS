import './Icon.css';

/** Line drawings on a 24 x 24 grid, one stroke width, round ends: made for this interface, so nothing has to be loaded. */
const DRAWINGS = {
  disk: 'M4 7.5A2.5 2.5 0 0 1 6.5 5h11A2.5 2.5 0 0 1 20 7.5v9a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 16.5zM4 13.5h16M16.5 16.3h.01M13.5 16.3h.01',
  stick:
    'M9 3.5h6v5.5H9zM7.5 9h9a1 1 0 0 1 1 1v8.5a2.5 2.5 0 0 1-2.5 2.5H9a2.5 2.5 0 0 1-2.5-2.5V10a1 1 0 0 1 1-1zM11 6.2h.01M13 6.2h.01',
  person: 'M12 11.5a3.75 3.75 0 1 0 0-7.5 3.75 3.75 0 0 0 0 7.5zM4.75 20c.6-3.6 3.5-5.75 7.25-5.75S18.65 16.4 19.25 20',
  lock: 'M7.5 10.5V8a4.5 4.5 0 0 1 9 0v2.5M7 10.5h10a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2v-5.5a2 2 0 0 1 2-2zM12 14.5v1.75',
  check: 'M12 20.5a8.5 8.5 0 1 0 0-17 8.5 8.5 0 0 0 0 17zM8.25 12.25l2.6 2.6 5-5.35',
  install: 'M12 3.75v10M7.75 9.75 12 14l4.25-4.25M4.5 15v2.5A2.5 2.5 0 0 0 7 20h10a2.5 2.5 0 0 0 2.5-2.5V15',
  key: 'M8.25 19.5a4.25 4.25 0 1 0 0-8.5 4.25 4.25 0 0 0 0 8.5zM11.25 12.25 19 4.5M15.5 8l2.75 2.75M8.25 15.25h.01',
  restart: 'M19.5 12a7.5 7.5 0 1 1-2.4-5.5M19.75 3.75V7.5H16',
} as const;

export type IconName = keyof typeof DRAWINGS;

/** Decoration next to words that say the same: hidden from screen readers. */
export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path d={DRAWINGS[name]} />
    </svg>
  );
}
