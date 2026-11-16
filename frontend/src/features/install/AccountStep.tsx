import { type FormEvent, useId } from 'react';
import { StepHeading } from './StepHeading';

interface AccountStepProps {
  username: string;
  hostname: string;
  onUsername: (value: string) => void;
  onHostname: (value: string) => void;
  onBack: () => void;
  onNext: () => void;
}

/**
 * Step 2: the account's name and the computer's name. The installer decides what is acceptable (and says so when it
 * refuses); the hints below are only to save a round trip.
 */
export function AccountStep({ username, hostname, onUsername, onHostname, onBack, onNext }: AccountStepProps) {
  const headingId = useId();
  const usernameId = useId();
  const usernameHint = useId();
  const hostnameId = useId();
  const hostnameHint = useId();

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onNext();
  };

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>Name the account and the computer</StepHeading>
      <form onSubmit={submit} className="install-form">
        <div className="install-field">
          <label htmlFor={usernameId}>Account name</label>
          <input
            id={usernameId}
            value={username}
            onChange={(event) => onUsername(event.target.value)}
            aria-describedby={usernameHint}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
          />
          <p id={usernameHint} className="install-field__hint">
            Lowercase letters, digits, - and _, starting with a letter.
          </p>
        </div>
        <div className="install-field">
          <label htmlFor={hostnameId}>Computer name</label>
          <input
            id={hostnameId}
            value={hostname}
            onChange={(event) => onHostname(event.target.value)}
            aria-describedby={hostnameHint}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
          />
          <p id={hostnameHint} className="install-field__hint">
            Lowercase letters, digits and -.
          </p>
        </div>
        <div className="install-actions">
          <button type="submit" className="install-button" disabled={username.trim() === '' || hostname.trim() === ''}>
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
