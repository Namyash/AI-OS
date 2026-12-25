import { useCallback, useEffect, useId, useState } from 'react';
import { StateMark } from '../../components/StateMark';
import type { ApiClient } from '../../services/api-client';
import { ApiError } from '../../services/api-error';
import { type Disk, fetchDisks } from '../../services/install';
import { StepHeading } from './StepHeading';
import { diskTitle, formatSize, refusalText } from './wording';

interface DiskStepProps {
  client: ApiClient;
  chosen: Disk | null;
  onChoose: (disk: Disk) => void;
  onNext: () => void;
}

type Listing = { status: 'loading' } | { status: 'failed' } | { status: 'ready'; disks: Disk[] };

/**
 * The chosen disk, if the list still has that very disk: same name, same size, still acceptable. A choice made from an
 * earlier list does not count for whatever now has its name; the installer would refuse it, and a radio button that looks
 * chosen already cannot be chosen again.
 */
function findChosen(listing: Listing, chosen: Disk | null): Disk | undefined {
  if (listing.status !== 'ready' || chosen === null) {
    return undefined;
  }
  return listing.disks.find(
    (disk) => disk.eligible && disk.name === chosen.name && disk.size_bytes === chosen.size_bytes,
  );
}

/** Step 1: which disk. Only the disks the installer itself would accept can be chosen; the others say why not. */
export function DiskStep({ client, chosen, onChoose, onNext }: DiskStepProps) {
  const [listing, setListing] = useState<Listing>({ status: 'loading' });
  const headingId = useId();
  const current = findChosen(listing, chosen);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setListing({ status: 'loading' });
      try {
        const disks = await fetchDisks(client, { signal });
        if (!signal?.aborted) {
          setListing({ status: 'ready', disks });
        }
      } catch (error) {
        if (!signal?.aborted && !(error instanceof ApiError && error.kind === 'aborted')) {
          setListing({ status: 'failed' });
        }
      }
    },
    [client],
  );

  useEffect(() => {
    const lifetime = new AbortController();
    void load(lifetime.signal);
    return () => lifetime.abort();
  }, [load]);

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>Choose the disk to install on</StepHeading>
      <p className="install-step__intro">
        Everything on the disk you choose will be erased. The disk the system started from cannot be chosen.
      </p>

      {listing.status === 'loading' && (
        <p className="install-note" role="status">
          <StateMark kind="dashed" />
          Looking for disks.
        </p>
      )}
      {listing.status === 'failed' && (
        <p className="install-note install-note--attention" role="alert">
          <StateMark kind="slashed" />
          The disks could not be listed.
        </p>
      )}
      {listing.status === 'ready' && listing.disks.length === 0 && (
        <p className="install-note" role="status">
          <StateMark kind="ring" />
          No disk was found.
        </p>
      )}
      {listing.status === 'ready' && listing.disks.length > 0 && (
        <fieldset className="disk-list">
          <legend className="visually-hidden">Disks</legend>
          {listing.disks.map((disk) => (
            <DiskChoice key={disk.name} disk={disk} selected={disk === current} onChoose={onChoose} />
          ))}
        </fieldset>
      )}

      <div className="install-actions">
        <button type="button" className="install-button" onClick={onNext} disabled={current === undefined}>
          Continue
        </button>
        <button type="button" className="install-button install-button--quiet" onClick={() => void load()}>
          Look again
        </button>
      </div>
    </section>
  );
}

function DiskChoice({ disk, selected, onChoose }: { disk: Disk; selected: boolean; onChoose: (disk: Disk) => void }) {
  const inputId = useId();
  const noteId = useId();
  const refusal = disk.eligible ? null : refusalText(disk.reason, disk.detail);
  return (
    <div className="disk-choice" data-eligible={disk.eligible}>
      <input
        id={inputId}
        type="radio"
        name="disk"
        checked={selected}
        disabled={!disk.eligible}
        aria-describedby={refusal === null ? undefined : noteId}
        onChange={() => onChoose(disk)}
      />
      <label htmlFor={inputId}>
        <span className="disk-choice__name">{diskTitle(disk.model)}</span>{' '}
        <span className="disk-choice__facts">
          {disk.name}, {formatSize(disk.size_bytes)}
          {disk.removable ? ', removable' : ''}
        </span>
      </label>
      {refusal !== null && (
        <p id={noteId} className="disk-choice__refusal">
          <StateMark kind="barred" />
          {refusal}
          {disk.detail !== null && disk.detail !== refusal && (
            <span className="disk-choice__detail"> {disk.detail}</span>
          )}
        </p>
      )}
    </div>
  );
}
