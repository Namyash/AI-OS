import { formatSize } from '../../components/formatSize';
import { useAttempt } from '../../hooks/useAttempt';
import { useFocusWhenShown } from '../../hooks/useFocusWhenShown';
import { ActionButton } from './ActionButton';
import { Note } from './Note';
import { describeRefusal } from './wording';

interface WorkProgressProps {
  /** What is being done with which model: "Bringing in ...", for example. */
  title: string;
  done: number;
  size: number;
  /** What there is to say about it besides, or an empty text. */
  message?: string;
  contactLost: boolean;
  /**
   * Whether it was begun by a button that is still on the page but has nothing to do any more: then this takes the focus.
   * Otherwise it does so only when the focus is nowhere.
   */
  takesFocus?: boolean;
  onStop: () => Promise<void>;
}

/** While gigabytes are on their way: how far it is, from what the backend reports, and a way to stop it. */
export function WorkProgress({
  title,
  done,
  size,
  message = '',
  contactLost,
  takesFocus = false,
  onStop,
}: WorkProgressProps) {
  const box = useFocusWhenShown<HTMLElement>({ onlyIfLost: !takesFocus });
  const { busy, problem, run } = useAttempt();
  const describe = (error: unknown) => describeRefusal(error, 'Nobody answered. It may go on.');

  return (
    <section ref={box} className="models__work" aria-label={title} tabIndex={-1}>
      <div>
        <progress className="progress__bar" max={size} value={done} aria-label="Done so far" />
        <p className="progress__caption">
          {title}: {done < size ? `${formatSize(done)} of ${formatSize(size)}` : 'checking it'}
        </p>
      </div>
      <ActionButton busy={busy} onPress={() => void run(onStop, describe)}>
        Stop
      </ActionButton>
      {message !== '' && !contactLost && <Note mark="dashed">{message}</Note>}
      {(contactLost || problem !== null) && (
        <Note mark="slashed" urgent>
          {problem ?? 'Nobody says how far it is at the moment. This page keeps asking.'}
        </Note>
      )}
    </section>
  );
}
