import type { Importing, Model } from '../../services/models';
import { EndNote } from './Note';
import { WorkProgress } from './WorkProgress';
import { describeEnd } from './wording';

/** Whether a model was brought in from a disc on this page. `waiting`: the store has not said yet whether it takes it. */
export type Begun = 'no' | 'waiting' | 'yes';

interface ImportNewsProps {
  importing: Importing;
  models: readonly Model[];
  contactLost: boolean;
  begun: Begun;
  /** Whether it is the file that was downloaded last. How it ended is said for the download then, unless it failed. */
  isOfDownload: boolean;
  /** Whether a download is on its way at this moment. */
  isDownloading: boolean;
  onStop: () => Promise<void>;
}

const END_MARKS = { done: 'solid', failed: 'slashed', stopped: 'ring', idle: 'ring' } as const;

/**
 * How far it is with the model that is being brought in, or how the last one has ended. A success is only worth a note for
 * whoever has waited for it here: the model is in the list. Why one was not brought in stays until another one is on its way,
 * because nothing else on the page says it.
 */
export function ImportNews({
  importing,
  models,
  contactLost,
  begun,
  isOfDownload,
  isDownloading,
  onStop,
}: ImportNewsProps) {
  const { phase, name, file, copied_bytes, size_bytes } = importing;
  if (phase === 'copying') {
    return (
      <WorkProgress
        title={`Bringing in ${name}`}
        done={copied_bytes}
        size={size_bytes}
        contactLost={contactLost}
        takesFocus={begun !== 'no'}
        onStop={onStop}
      />
    );
  }
  const isHere = phase === 'done' && models.some((model) => model.file === file);
  const isNews =
    phase === 'failed'
      ? begun !== 'no' || !isDownloading
      : begun === 'yes' && !isOfDownload && (phase === 'stopped' || isHere);
  return isNews ? (
    <EndNote mark={END_MARKS[phase]} urgent={phase === 'failed'}>
      {describeEnd(importing)}
    </EndNote>
  ) : null;
}
