import { useId, useState } from 'react';
import { formatSize } from '../../components/formatSize';
import { PageLayout, type PagePosition } from '../../components/PageLayout';
import { StateMark } from '../../components/StateMark';
import type { Disk } from '../../services/install';
import { diskTitle, type Refusal } from './wording';

interface ReviewStepProps {
  position: PagePosition;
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
  position,
  disk,
  username,
  hostname,
  submitting,
  refusal,
  onConfirm,
  onBack,
  onChooseDisk,
}: ReviewStepProps) {
  const confirmId = useId();
  const [typed, setTyped] = useState('');

  const submit = () => {
    if (typed === disk.name && !submitting) {
      onConfirm(typed);
    }
  };

  return (
    <PageLayout
      title="Check, then install"
      icon="check"
      position={position}
      onSubmit={submit}
      actions={
        <>
          <button type="submit" className="button button--danger" disabled={typed !== disk.name || submitting}>
            {submitting ? 'Starting' : 'Erase the disk and install'}
          </button>
          <button type="button" className="button" onClick={onBack} disabled={submitting}>
            Back
          </button>
          {refusal?.chooseDiskAgain === true && (
            <button type="button" className="button" onClick={onChooseDisk}>
              Choose the disk again
            </button>
          )}
        </>
      }
    >
      <dl className="summary well">
        <div>
          <dt>Disk</dt>
          <dd>
            {diskTitle(disk.model)}, {disk.name}, {formatSize(disk.size_bytes)}
          </dd>
        </div>
        <div>
          <dt>Account</dt>
          <dd>{username}</dd>
        </div>
        <div>
          <dt>Computer name</dt>
          <dd>{hostname}</dd>
        </div>
        <div>
          <dt>Protection</dt>
          <dd>The disk will be encrypted and locked with your passphrase.</dd>
        </div>
      </dl>
      <p className="note note--danger">
        <StateMark kind="barred" />
        Everything on {disk.name} will be erased. This cannot be undone.
      </p>

      {refusal !== null && (
        <div className="note note--attention" role="alert">
          <StateMark kind="slashed" />
          <span>{refusal.text}</span>
        </div>
      )}

      <div className="field">
        <label className="field__label" htmlFor={confirmId}>
          Type <strong>{disk.name}</strong> to confirm
        </label>
        <input
          id={confirmId}
          className="field__input"
          value={typed}
          onChange={(event) => setTyped(event.target.value)}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
        />
      </div>
    </PageLayout>
  );
}
