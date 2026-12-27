import { useCallback, useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import { type DownloadView, fileHere, useDownload } from '../../hooks/useDownload';
import { lastImport, type ModelsView, useModels } from '../../hooks/useModels';
import type { ApiClient } from '../../services/api-client';
import type { Assistant } from '../../services/assistant';
import {
  continueDownload,
  type DownloadRequest,
  type FileDownload,
  startDownload,
  stopDownload,
} from '../../services/downloads';
import {
  deleteModel,
  type Importing,
  type Model,
  type ModelOnDisc,
  startImport,
  stopImport,
} from '../../services/models';
import { DiscSection } from './DiscSection';
import { DownloadNews } from './DownloadNews';
import { type Begun, ImportNews } from './ImportNews';
import { InternetSection } from './InternetSection';
import { ModelList } from './ModelList';
import './models.css';
import { Note } from './Note';

interface ModelsPageProps {
  client: ApiClient;
  onBack: () => void;
  /** Which model is in use; `null` as long as nobody has said. */
  assistant: Assistant | null;
  /** Both reject with an ApiError when it was refused; its `detail` is a sentence for the person. */
  onUse: (file: string) => Promise<void>;
  onStopUsing: () => Promise<void>;
}

/**
 * The models: which are here and which of them is in use, what lies in the disc drives, what can be downloaded, and how far it
 * is with one that is coming in. Everything on it is what the backend says; the page only remembers what the person has done
 * on it.
 */
export function ModelsPage({ client, onBack, assistant, onUse, onStopUsing }: ModelsPageProps) {
  const models = useModels(client);
  const { view, refresh } = models;
  const { view: downloads, refresh: lookAtDownload } = useDownload(client, models);
  const [begun, setBegun] = useState<Begun>('no');
  const [looks, setLooks] = useState(0);

  const importing = lastImport(view);
  const isDownloading = isOnItsWay(downloads);
  const isOfDownload = isAbout(importing, downloads);

  // These stay the same functions. While a model is coming in, this page is drawn again every second; the lists on it are
  // remembered (`memo`), and only another function or another content would have them drawn again as well.
  const bringIn = useCallback(
    async (drive: string, model: ModelOnDisc) => {
      setBegun('waiting');
      try {
        await doAndLook(() => startImport(client, drive, model), refresh, isCopying);
        setBegun('yes');
      } catch (error) {
        setBegun('no');
        throw error;
      }
    },
    [client, refresh],
  );
  const remove = useCallback(
    ({ file }: Model) =>
      doAndLook(
        () => deleteModel(client, file),
        refresh,
        (now) => !isListed(now, file),
      ),
    [client, refresh],
  );
  const download = useCallback(
    (request: DownloadRequest) => doAndLook(() => startDownload(client, request), lookAtDownload, isOnItsWay),
    [client, lookAtDownload],
  );
  const stopBringingIn = () =>
    doAndLook(
      () => stopImport(client),
      refresh,
      (now) => !isCopying(now),
    );
  const stopDownloading = () => doAndLook(() => stopDownload(client), lookAtDownload, isStopped);
  const goOn = (broken: FileDownload) => doAndLook(() => continueDownload(client, broken), lookAtDownload, isOnItsWay);

  const lookAgain = () => {
    setLooks(looks + 1);
    void refresh();
    void lookAtDownload();
  };

  return (
    <main className="sheet glass" aria-label="Models">
      <PageLayout
        title="Models"
        icon="model"
        actions={
          <>
            <button type="button" className="button" onClick={onBack}>
              Back
            </button>
            <button type="button" className="button" onClick={lookAgain}>
              Look again
            </button>
          </>
        }
      >
        <p className="page__intro">
          A model is the file that the assistant thinks with. Use one that is here, or bring in another one: from a
          disc, or from the internet.
        </p>

        {view.status === 'loading' && <Note mark="dashed">Looking for models.</Note>}
        {view.status === 'failed' && (
          <Note mark="slashed" urgent>
            The models could not be listed. This page keeps asking.
          </Note>
        )}
        {view.status === 'ready' && (
          <>
            {downloads.status === 'ready' && (
              <DownloadNews
                news={downloads}
                models={view.models}
                importing={isOfDownload ? importing : null}
                onStop={stopDownloading}
                onGoOn={goOn}
              />
            )}
            {importing !== null && (
              <ImportNews
                importing={importing}
                models={view.models}
                contactLost={view.contact === 'lost'}
                begun={begun}
                isOfDownload={isOfDownload}
                isDownloading={isDownloading}
                onStop={stopBringingIn}
              />
            )}
            <ModelList
              key={`here ${looks}`} // a new look forgets what was refused, and closes a question that was left open
              models={view.models}
              assistant={assistant}
              onUse={onUse}
              onStopUsing={onStopUsing}
              onDelete={remove}
            />
            <DiscSection
              key={`discs ${looks}`}
              client={client}
              look={view.models.map(({ file }) => file).join('/')}
              busy={isCopying(view)}
              onBringIn={bringIn}
            />
            <InternetSection client={client} service={downloads.status} busy={isDownloading} onDownload={download} />
          </>
        )}
      </PageLayout>
    </main>
  );
}

/**
 * Does what the person has asked for, and looks how things are then. Also when it failed: an answer can get lost although
 * the thing was done, and then there is nothing to complain about.
 */
async function doAndLook<T>(
  action: () => Promise<unknown>,
  look: () => Promise<T>,
  isDone: (now: T) => boolean,
): Promise<void> {
  try {
    await action();
  } catch (error) {
    if (isDone(await look())) {
      return;
    }
    throw error;
  }
  await look();
}

function isListed(now: ModelsView, file: string): boolean {
  return now.status !== 'ready' || now.models.some((model) => model.file === file);
}

function isCopying(now: ModelsView): boolean {
  return lastImport(now)?.phase === 'copying';
}

function isOnItsWay(now: DownloadView): boolean {
  return now.status === 'ready' && now.onItsWay;
}

function isStopped(now: DownloadView): boolean {
  return now.status === 'ready' && now.contact === 'ok' && ['idle', 'stopped'].includes(now.download.phase);
}

/** Whether what the store brings in, or has brought in last, is the file that was downloaded last. */
function isAbout(importing: Importing | null, downloads: DownloadView): boolean {
  return (
    downloads.status === 'ready' &&
    downloads.download.phase === 'received' &&
    importing?.file === fileHere(downloads.download)
  );
}
