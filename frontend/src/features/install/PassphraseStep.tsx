import { type FormEvent, useId } from 'react';
import { StepHeading } from './StepHeading';

interface PassphraseStepProps {
  passphrase: string;
  repeat: string;
  minLength: number;
  maxLength: number;
  onPassphrase: (value: string) => void;
  onRepeat: (value: string) => void;
  onBack: () => void;
  onNext: () => void;
}

/** What is wrong with the two entries, in words, or null when they can be used. Length limits come from the installer. */
export function passphraseProblem(passphrase: string, repeat: string, min: number, max: number): string | null {
  if (passphrase.length < min) {
    return `Use at least ${min} characters (${passphrase.length} so far).`;
  }
  if (passphrase.length > max) {
    return `Use at most ${max} characters.`;
  }
  if (passphrase !== repeat) {
    return 'The two entries are not the same.';
  }
  return null;
}

/**
 * Step 3: the passphrase that unlocks the disk at every start. It is held only in this page's memory, is typed twice,
 * and is sent once, when the installation starts.
 */
export function PassphraseStep(props: PassphraseStepProps) {
  const { passphrase, repeat, minLength, maxLength, onPassphrase, onRepeat, onBack, onNext } = props;
  const headingId = useId();
  const passphraseId = useId();
  const repeatId = useId();
  const statusId = useId();
  const problem = passphraseProblem(passphrase, repeat, minLength, maxLength);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (problem === null) {
      onNext();
    }
  };

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>Choose the passphrase</StepHeading>
      <p className="install-step__intro">
        You will type it every time the computer starts. If it is forgotten, only the recovery key (shown at the end)
        can unlock the disk.
      </p>
      <form onSubmit={submit} className="install-form">
        <div className="install-field">
          <label htmlFor={passphraseId}>Passphrase</label>
          <input
            id={passphraseId}
            type="password"
            value={passphrase}
            onChange={(event) => onPassphrase(event.target.value)}
            aria-describedby={statusId}
            autoComplete="new-password"
          />
        </div>
        <div className="install-field">
          <label htmlFor={repeatId}>Type it again</label>
          <input
            id={repeatId}
            type="password"
            value={repeat}
            onChange={(event) => onRepeat(event.target.value)}
            aria-describedby={statusId}
            autoComplete="new-password"
          />
        </div>
        <p id={statusId} className="install-field__hint" role="status">
          {passphrase === '' && repeat === ''
            ? `At least ${minLength} characters.`
            : (problem ?? 'The two entries match.')}
        </p>
        <div className="install-actions">
          <button type="submit" className="install-button" disabled={problem !== null}>
            Continue
          </button>
          <button type="button" className="install-button install-button--quiet" onClick={onBack}>
            Back
          </button>
        </div>
      </form>
    </section>
  );
}
