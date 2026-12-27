import { type ReactNode, useState } from 'react';
import { useAttempt } from '../../hooks/useAttempt';
import { useFocusWhenShown } from '../../hooks/useFocusWhenShown';
import { ActionButton } from './ActionButton';
import { Note } from './Note';

interface QuestionProps {
  question: string;
  /** What one has to know to answer it. */
  children?: ReactNode;
  yes: string;
  no: string;
  /** Whether yes takes something away for good. */
  danger?: boolean;
  /** Does it. Rejects when it was not done. */
  onYes: () => Promise<void>;
  /** What to say then. */
  describe: (error: unknown) => string;
}

interface AskFirstProps extends QuestionProps {
  /** The button that leads to the question. */
  button: string;
  /** The same for somebody who does not see where it stands. */
  buttonName: string;
  /** Nothing can be asked now, and a question that is open has become pointless. */
  disabled?: boolean;
}

/**
 * A button for something that is done only after one more question. The question takes the place of the button, and the
 * focus with it; "no" gives both back.
 */
export function AskFirst({ button, buttonName, disabled = false, ...question }: AskFirstProps) {
  const [asking, setAsking] = useState(false);
  if (asking && disabled) {
    setAsking(false); // or it would be there again, unasked, as soon as the button can be pressed again
  }
  return asking ? (
    <Question {...question} onEnd={() => setAsking(false)} />
  ) : (
    <Opener name={buttonName} disabled={disabled} onPress={() => setAsking(true)}>
      {button}
    </Opener>
  );
}

interface OpenerProps {
  name: string;
  disabled: boolean;
  onPress: () => void;
  children: string;
}

/** It takes the focus when that is nowhere: after a "no" the button that had it is gone. */
function Opener({ name, disabled, onPress, children }: OpenerProps) {
  const button = useFocusWhenShown<HTMLButtonElement>({ onlyIfLost: true });
  return (
    <ActionButton ref={button} aria-label={name} disabled={disabled} onPress={onPress}>
      {children}
    </ActionButton>
  );
}

function Question({
  question,
  children,
  yes,
  no,
  danger = false,
  onYes,
  describe,
  onEnd,
}: QuestionProps & { onEnd: () => void }) {
  const box = useFocusWhenShown<HTMLFieldSetElement>();
  const { busy, problem, run } = useAttempt();
  const answer = async () => {
    await onYes();
    onEnd();
  };
  return (
    <fieldset ref={box} className="model__question" tabIndex={-1}>
      <legend>{question}</legend>
      {children}
      {problem !== null && (
        <Note mark="slashed" urgent>
          {problem}
        </Note>
      )}
      <ActionButton look={danger ? 'danger' : 'primary'} busy={busy} onPress={() => void run(answer, describe)}>
        {yes}
      </ActionButton>
      <ActionButton busy={busy} onPress={onEnd}>
        {no}
      </ActionButton>
    </fieldset>
  );
}
