import { useId } from 'react';
import { PageLayout, type PagePosition } from '../../components/PageLayout';

interface PassphraseStepProps {
  position: PagePosition;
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
  const { position, passphrase, repeat, minLength, maxLength, onPassphrase, onRepeat, onBack, onNext } = props;
  const passphraseId = useId();
  const repeatId = useId();
  const statusId = useId();
  const problem = passphraseProblem(passphrase, repeat, minLength, maxLength);

  const submit = () => {
    if (problem === null) {
      onNext();
    }
  };

  return (
    <PageLayout
      title="Choose the passphrase"
      icon="lock"
      position={position}
      onSubmit={submit}
      actions={
        <>
          <button type="submit" className="button button--primary" disabled={problem !== null}>
            Continue
          </button>
          <button type="button" className="button" onClick={onBack}>
            Back
          </button>
        </>
      }
    >
      <p className="page__intro">
        You will type it every time the computer starts. If it is forgotten, only the recovery key (shown at the end)
        can unlock the disk.
      </p>
      <div className="field">
        <label className="field__label" htmlFor={passphraseId}>
          Passphrase
        </label>
        <input
          id={passphraseId}
          className="field__input"
          type="password"
          value={passphrase}
          onChange={(event) => onPassphrase(event.target.value)}
          aria-describedby={statusId}
          autoComplete="new-password"
        />
      </div>
      <div className="field">
        <label className="field__label" htmlFor={repeatId}>
          Type it again
        </label>
        <input
          id={repeatId}
          className="field__input"
          type="password"
          value={repeat}
          onChange={(event) => onRepeat(event.target.value)}
          aria-describedby={statusId}
          autoComplete="new-password"
        />
      </div>
      <p id={statusId} className="field__hint" role="status">
        {passphrase === '' && repeat === ''
          ? `At least ${minLength} characters.`
          : (problem ?? 'The two entries match.')}
      </p>
    </PageLayout>
  );
}
