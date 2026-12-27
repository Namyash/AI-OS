import type { ReactNode, Ref } from 'react';
import { StateMark, type StateMarkKind } from '../../components/StateMark';
import { useFocusWhenShown } from '../../hooks/useFocusWhenShown';

interface NoteProps {
  mark: StateMarkKind;
  /** Something the person has to know at once: a screen reader says it right away, not when there is a pause. */
  urgent?: boolean;
  /** Text, and nothing else: it stands beside the mark as one piece. */
  children: ReactNode;
}

/** A line that says how something stands. */
export function Note({ mark, urgent = false, ref, children }: NoteProps & { ref?: Ref<HTMLDivElement> }) {
  return (
    <div
      ref={ref}
      className={`note models__note${urgent ? ' note--attention' : ''}`}
      role={urgent ? 'alert' : 'status'}
      tabIndex={ref === undefined ? undefined : -1}
    >
      <StateMark kind={mark} />
      {children}
    </div>
  );
}

/** A note that stands where the progress was. If that had the focus, or its button, the focus would be nowhere now. */
export function EndNote(note: NoteProps) {
  const element = useFocusWhenShown<HTMLDivElement>({ onlyIfLost: true });
  return <Note ref={element} {...note} />;
}
