import { formatSize } from '../../components/formatSize';
import { useAttempt } from '../../hooks/useAttempt';
import { type DownloadView, fileHere } from '../../hooks/useDownload';
import { useFocusWhenShown } from '../../hooks/useFocusWhenShown';
import type { FileDownload } from '../../services/downloads';
import type { Importing, Model } from '../../services/models';
import { ActionButton } from './ActionButton';
import { EndNote, Note } from './Note';
import { WorkProgress } from './WorkProgress';
import { describeRefusal } from './wording';

interface DownloadNewsProps {
  /** What is known of the last download. */
  news: Extract<DownloadView, { status: 'ready' }>;
  models: readonly Model[];
  /** The import of the received file, once the store has begun with it. */
  importing: Importing | null;
  /** Stops it, and deletes what has come in. */
  onStop: () => Promise<void>;
  onGoOn: (download: FileDownload) => Promise<void>;
}

/**
 * How far it is with the last download, or how it ended. A good end is only worth a note for whoever has waited for it here:
 * the model is in the list. Why there is none stays until the next one, because nothing else on the page says it.
 */
export function DownloadNews({ news, models, importing, onStop, onGoOn }: DownloadNewsProps) {
  const { download, contact, onItsWay, followed } = news;
  switch (download.phase) {
    case 'downloading':
      return (
        <WorkProgress
          title={`Downloading ${download.file}`}
          done={download.received_bytes}
          size={download.size_bytes}
          message={download.message}
          contactLost={contact === 'lost'}
          onStop={onStop}
        />
      );
    case 'received': {
      if (onItsWay) {
        return importing?.phase === 'copying' ? null : ( // the page shows how far that is already
          <EndNote mark="dashed">{`${download.file} is downloaded. It is being checked and brought in.`}</EndNote>
        );
      }
      if (!followed) {
        return null;
      }
      const model = models.find(({ file }) => file === fileHere(download));
      if (model !== undefined) {
        return (
          <EndNote mark="solid">{`${model.name} is here. Its checksum is the one that huggingface.co names.`}</EndNote>
        );
      }
      return importing?.phase === 'stopped' ? <Stopped file={download.file} /> : null;
    }
    case 'failed':
      return <Failure download={download} onStop={onStop} onGoOn={onGoOn} />;
    case 'stopped':
      return followed ? <Stopped file={download.file} /> : null;
    default:
      return null;
  }
}

/** By the person, while it was being downloaded or while the store was bringing it in: that makes no difference to them. */
function Stopped({ file }: { file: string }) {
  return <EndNote mark="ring">{`Stopped. Nothing of ${file} was kept.`}</EndNote>;
}

/** Why it failed. When only the connection broke, what has come in is still here, and the person says what becomes of it. */
function Failure({
  download,
  onStop,
  onGoOn,
}: Pick<DownloadNewsProps, 'onStop' | 'onGoOn'> & { download: FileDownload }) {
  const box = useFocusWhenShown<HTMLElement>({ onlyIfLost: true });
  const { busy, problem, run } = useAttempt();
  const { file, reason, message, received_bytes, size_bytes } = download;
  const canGoOn = reason === 'no-connection';
  const describe = (error: unknown) =>
    describeRefusal(error, 'The download service did not answer. Try again in a moment.');
  return (
    <section ref={box} className="models__work" aria-label={`Download of ${file}`} tabIndex={-1}>
      <Note mark="slashed" urgent>
        {file} was not brought in. {message}
        {canGoOn && received_bytes > 0 && ` So far: ${formatSize(received_bytes)} of ${formatSize(size_bytes)}.`}
      </Note>
      {canGoOn && (
        <div className="models__answers">
          <ActionButton look="primary" busy={busy} onPress={() => void run(() => onGoOn(download), describe)}>
            Go on
          </ActionButton>
          <ActionButton busy={busy} onPress={() => void run(onStop, describe)}>
            Give up
          </ActionButton>
        </div>
      )}
      {problem !== null && (
        <Note mark="slashed" urgent>
          {problem}
        </Note>
      )}
    </section>
  );
}
