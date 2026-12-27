import { useId } from 'react';
import { PageLayout, type PagePosition } from '../../components/PageLayout';

interface AccountStepProps {
  position: PagePosition;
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
export function AccountStep({
  position,
  username,
  hostname,
  onUsername,
  onHostname,
  onBack,
  onNext,
}: AccountStepProps) {
  const usernameId = useId();
  const usernameHint = useId();
  const hostnameId = useId();
  const hostnameHint = useId();

  return (
    <PageLayout
      title="Name the account and the computer"
      icon="person"
      position={position}
      onSubmit={onNext}
      actions={
        <>
          <button
            type="submit"
            className="button button--primary"
            disabled={username.trim() === '' || hostname.trim() === ''}
          >
            Continue
          </button>
          <button type="button" className="button" onClick={onBack}>
            Back
          </button>
        </>
      }
    >
      <div className="field">
        <label className="field__label" htmlFor={usernameId}>
          Account name
        </label>
        <input
          id={usernameId}
          className="field__input"
          value={username}
          onChange={(event) => onUsername(event.target.value)}
          aria-describedby={usernameHint}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={64}
        />
        <p id={usernameHint} className="field__hint">
          Lowercase letters, digits, - and _, starting with a letter.
        </p>
      </div>
      <div className="field">
        <label className="field__label" htmlFor={hostnameId}>
          Computer name
        </label>
        <input
          id={hostnameId}
          className="field__input"
          value={hostname}
          onChange={(event) => onHostname(event.target.value)}
          aria-describedby={hostnameHint}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          maxLength={64}
        />
        <p id={hostnameHint} className="field__hint">
          Lowercase letters, digits and -.
        </p>
      </div>
    </PageLayout>
  );
}
