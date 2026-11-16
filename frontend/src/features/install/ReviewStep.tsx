import { type FormEvent, useId, useState } from 'react';
import { StateMark } from '../../components/StateMark';
import type { Disk } from '../../services/install';
import { StepHeading } from './StepHeading';
import { diskTitle, formatSize, type Refusal } from './wording';

interface ReviewStepProps {
  disk: Disk;
  username: string;
  hostname: string;
  submitting: boolean;
  refusal: Refusal | null;
  onConfirm: (typedName: string) => void;
  onBack: () => void;
  onChooseDisk: () => void;
}

/**
 * Step 4: the last look. The one destructive control is behind the disk's own name: typing it is what says "this disk",
 * and the installer checks it again (a name typed for another disk is refused there too).
 */
export function ReviewStep({
  disk,
  username,
  hostname,
  submitting,
  refusal,
  onConfirm,
  onBack,
  onChooseDisk,
}: ReviewStepProps) {
  const headingId = useId();
  const confirmId = useId();
  const [typed, setTyped] = useState('');

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (typed === disk.name && !submitting) {
      onConfirm(typed);
    }
  };

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>Check, then install</StepHeading>
      <dl className="install-summary">
        <dt>Disk</dt>
        <dd>
          {diskTitle(disk.model)}, {disk.name}, {formatSize(disk.size_bytes)}
        </dd>
        <dt>Account</dt>
        <dd>{username}</dd>
        <dt>Computer name</dt>
        <dd>{hostname}</dd>
        <dt>Protection</dt>
        <dd>The disk will be encrypted and locked with your passphrase.</dd>
      </dl>
      <p className="install-warning">
        <StateMark kind="barred" />
        Everything on {disk.name} will be erased. This cannot be undone.
      </p>

      {refusal !== null && (
        <div className="install-note install-note--attention" role="alert">
          <StateMark kind="slashed" />
          <span>{refusal.text}</span>
        </div>
      )}

      <form onSubmit={submit} className="install-form">
        <div className="install-field">
          <label htmlFor={confirmId}>
            Type <strong>{disk.name}</strong> to confirm
          </label>
          <input
            id={confirmId}
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
          />
        </div>
        <div className="install-actions">
          <button
            type="submit"
            className="install-button install-button--danger"
            disabled={typed !== disk.name || submitting}
          >
            {submitting ? 'Starting' : 'Erase the disk and install'}
          </button>
          <button type="button" className="install-button install-button--quiet" onClick={onBack} disabled={submitting}>
            Back
          </button>
          {refusal?.chooseDiskAgain === true && (
            <button type="button" className="install-button install-button--quiet" onClick={onChooseDisk}>
              Choose the disk again
            </button>
          )}
        </div>
      </form>
    </section>
  );
}
