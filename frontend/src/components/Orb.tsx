import './Orb.css';

/** The glass sphere that stands for the assistant. A picture without a meaning of its own, so nothing is read out. */
export function Orb({ size }: { size: 'mark' | 'full' }) {
  return <span className={`orb orb--${size}`} aria-hidden="true" />;
}
