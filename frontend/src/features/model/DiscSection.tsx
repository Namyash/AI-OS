import { memo, useEffect, useState } from 'react';
import { formatSize } from '../../components/formatSize';
import { useAttempt } from '../../hooks/useAttempt';
import type { ApiClient } from '../../services/api-client';
import { type Disc, fetchDiscs, type ModelOnDisc } from '../../services/models';
import { ActionButton } from './ActionButton';
import { ModelEntry } from './ModelEntry';
import { Note } from './Note';
import { describeRefusal, fitMark, joinFacts, nameAmong } from './wording';

type Listing = { status: 'loading' } | { status: 'failed' } | { status: 'ready'; discs: Disc[] };

interface DiscSectionProps {
  client: ApiClient;
  /** The discs are read again whenever this changes. */
  look: string;
  /** Whether a model is being brought in already: they come one after the other. */
  busy: boolean;
  /** Rejects when it was not begun. */
  onBringIn: (drive: string, model: ModelOnDisc) => Promise<void>;
}

/** What lies in the disc drives, and which of it can be brought in. What cannot says why. */
export const DiscSection = memo(function DiscSection({ client, look, busy, onBringIn }: DiscSectionProps) {
  const [listing, setListing] = useState<Listing>({ status: 'loading' });
  // One at a time, whatever disc it is on. Why the last one was refused is shown with it, until something else is tried.
  const { busy: waiting, problem, run } = useAttempt();
  const [asked, setAsked] = useState('');

  const bringIn = (drive: string, model: ModelOnDisc) => {
    setAsked(`${drive} ${model.path}`);
    void run(
      () => onBringIn(drive, model),
      (error) => describeRefusal(error, 'The model store did not answer. Try again in a moment.'),
    );
  };

  // biome-ignore lint/correctness/useExhaustiveDependencies: `look` is not used in here, it is the reason to look again
  useEffect(() => {
    const lifetime = new AbortController();
    setListing({ status: 'loading' });
    fetchDiscs(client, { signal: lifetime.signal }).then(
      (discs) => !lifetime.signal.aborted && setListing({ status: 'ready', discs }),
      () => !lifetime.signal.aborted && setListing({ status: 'failed' }),
    );
    return () => lifetime.abort();
  }, [client, look]);

  return (
    <section aria-labelledby="models-on-discs" className="models__section">
      <h3 id="models-on-discs" className="models__heading">
        In the disc drive
      </h3>
      {listing.status === 'loading' && <Note mark="dashed">Looking at what is in the drive.</Note>}
      {listing.status === 'failed' && (
        <Note mark="slashed" urgent>
          The model store did not answer. Look again in a moment.
        </Note>
      )}
      {listing.status === 'ready' && listing.discs.length === 0 && (
        <Note mark="ring">This computer has no disc drive.</Note>
      )}
      {listing.status === 'ready' &&
        listing.discs.map((disc) => (
          <DiscContent
            key={disc.drive}
            disc={disc}
            busy={busy}
            waiting={waiting}
            problemWith={({ path }) => (asked === `${disc.drive} ${path}` ? problem : null)}
            onBringIn={(model) => bringIn(disc.drive, model)}
          />
        ))}
      <p className="models__help">
        A model comes in on a disc image: put its file (.gguf) into an image (.iso), insert that into the disc drive of
        this machine, and look again.
      </p>
    </section>
  );
});

interface DiscContentProps {
  disc: Disc;
  busy: boolean;
  /** Whether the store was asked to bring one in and has not answered yet. */
  waiting: boolean;
  /** Why the store refused this one, when that is what was tried last. */
  problemWith: (model: ModelOnDisc) => string | null;
  onBringIn: (model: ModelOnDisc) => void;
}

function DiscContent({ disc, busy, waiting, problemWith, onBringIn }: DiscContentProps) {
  const theDisc = disc.label === '' ? 'the disc' : `the disc ${disc.label}`;
  if (disc.reason !== null || disc.models.length === 0) {
    return (
      <Note mark={disc.reason === null || disc.reason === 'no-disc' ? 'ring' : 'slashed'}>
        {disc.reason === null ? `There is no model on ${theDisc}.` : disc.message}
      </Note>
    );
  }
  const names = disc.models.map(({ name }) => name);
  return (
    <>
      <ul className="models__list well" aria-label={`On ${theDisc}`}>
        {disc.models.map((model) => (
          <ModelEntry
            key={model.path}
            name={model.name}
            facts={joinFacts(model.path, formatSize(model.size_bytes))}
            state={{ mark: model.reason === null ? fitMark(model.fit) : 'barred', words: model.message }}
            problem={problemWith(model)}
          >
            {model.reason === null && (
              <ActionButton
                look="primary"
                aria-label={`Bring in ${nameAmong(names, model.name, model.path)}`}
                busy={waiting}
                disabled={busy}
                onPress={() => onBringIn(model)}
              >
                Bring in
              </ActionButton>
            )}
          </ModelEntry>
        ))}
      </ul>
      {disc.more > 0 && (
        <p className="models__help">
          {disc.more} more on this disc are not shown. Look again, or put them on a disc of their own.
        </p>
      )}
    </>
  );
}
