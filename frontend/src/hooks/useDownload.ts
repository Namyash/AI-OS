import { useCallback, useRef, useState } from 'react';
import type { ApiClient } from '../services/api-client';
import { ApiError } from '../services/api-error';
import { type Download, type FileDownload, fetchDownload } from '../services/downloads';
import type { Importing } from '../services/models';
import { retryDelayMs } from './useBackendHealth';
import { lastImport, type ModelsView } from './useModels';
import { useRepeated } from './useRepeated';

/** Delay between two looks while a model is coming in. */
export const DOWNLOAD_POLL_INTERVAL_MS = 1_000;
export const DOWNLOAD_RETRY_BASE_MS = 1_000;
export const DOWNLOAD_RETRY_MAX_MS = 15_000;

interface KnownDownload {
  status: 'ready';
  contact: 'ok' | 'lost';
  download: Download;
  /** Whether it is still on its way: being downloaded, or received and not in the list of the models yet. */
  onItsWay: boolean;
  /** Whether something has happened to it while the page was open: then somebody has waited for how it ends. */
  followed: boolean;
  /** The import before this download, as far as it was looked for. */
  earlier: Importing | null;
}

/**
 * - `loading`: the first answer is not in yet.
 * - `unavailable`: there is no download service.
 * - `ready`: `contact` is `lost` while nobody answers any more; what is known is then the last thing that was said.
 */
export type DownloadView = { status: 'loading' } | { status: 'unavailable' } | KnownDownload;

export interface DownloadOptions {
  pollIntervalMs?: number;
  retryBaseMs?: number;
  retryMaxMs?: number;
}

/** What the file of a download is called among the models: what the backend says, or else the last part of its name there. */
export function fileHere({ path, file }: FileDownload): string {
  return path ?? file.slice(file.lastIndexOf('/') + 1);
}

/**
 * What is known of the last download. When the store has taken the file, the backend may have nothing more to say about it:
 * then what was seen of it here still counts, and the list of the models says what has become of it.
 */
function nowKnown(before: Download, said: Download): Download {
  const wasComing = before.phase === 'downloading' || before.phase === 'received';
  return said.phase === 'idle' && wasComing ? { ...before, phase: 'received' } : said;
}

/**
 * Whether a received file is still to come into the list of the models. The backend sees to that by itself, so the page
 * hears of it only here. Once the store has ended with the file nothing more will come, however it ended: a model that was
 * brought in and is not in the list was deleted since. An import that had ended `earlier` says nothing about this one, even
 * when it was the same file.
 */
function isStillToCome(download: FileDownload, now: ModelsView, earlier: Importing | null): boolean {
  if (now.status !== 'ready') {
    return true;
  }
  const file = fileHere(download);
  const { models, importing } = now;
  const hasEnded = importing?.file === file && importing.phase !== 'copying' && !isSame(importing, earlier);
  return !hasEnded && !models.some((model) => model.file === file);
}

/** Whether this was over already the last time. Then it stays over: the person can have deleted the model since. */
function hasArrived(before: KnownDownload | null, { file }: FileDownload): boolean {
  return before?.download.phase === 'received' && before.download.file === file && !before.onItsWay;
}

function isSame(one: Importing, other: Importing | null): boolean {
  return (
    one.phase === other?.phase &&
    one.file === other.file &&
    one.copied_bytes === other.copied_bytes &&
    one.message === other.message
  );
}

/**
 * How far it is with the model that is being downloaded, until it is in the list of the models. That is asked every
 * `pollIntervalMs`; when nothing is coming in, only `refresh` asks again (after the person did something), and returns what is
 * known then. None of this reaches anything outside of this computer. `models` is what `useModels` returns.
 */
export function useDownload(
  client: ApiClient,
  models: { view: ModelsView; refresh: () => Promise<ModelsView> },
  {
    pollIntervalMs = DOWNLOAD_POLL_INTERVAL_MS,
    retryBaseMs = DOWNLOAD_RETRY_BASE_MS,
    retryMaxMs = DOWNLOAD_RETRY_MAX_MS,
  }: DownloadOptions = {},
): { view: DownloadView; refresh: () => Promise<DownloadView> } {
  const { view: list, refresh: lookAtModels } = models;
  const [known, setKnown] = useState<DownloadView>({ status: 'loading' });
  const latest = useRef(known);
  const failures = useRef(0);

  const ask = useCallback(
    async (signal: AbortSignal): Promise<number | null> => {
      const show = (now: DownloadView) => {
        latest.current = now;
        setKnown(now);
      };
      const before = latest.current.status === 'ready' ? latest.current : null;
      try {
        const said = await fetchDownload(client, signal);
        const download = nowKnown(before?.download ?? { phase: 'idle' }, said);
        let onItsWay = download.phase === 'downloading';
        let earlier = before?.onItsWay ? before.earlier : null;
        if (onItsWay && !before?.onItsWay) {
          earlier = lastImport(await lookAtModels());
        } else if (download.phase === 'received' && !hasArrived(before, download)) {
          onItsWay = isStillToCome(download, await lookAtModels(), earlier) && said.phase === 'received';
        }
        if (signal.aborted) {
          return null;
        }
        failures.current = 0;
        const hasChanged = before !== null && (before.followed || before.download.phase !== download.phase);
        show({ status: 'ready', contact: 'ok', download, onItsWay, followed: onItsWay || hasChanged, earlier });
        return onItsWay ? pollIntervalMs : null;
      } catch (error) {
        if (signal.aborted || (error instanceof ApiError && error.kind === 'aborted')) {
          return null;
        }
        show(before?.onItsWay ? { ...before, contact: 'lost' } : { status: 'unavailable' });
        failures.current += 1;
        const isAnswer = error instanceof ApiError && error.kind === 'http';
        return isAnswer && !before?.onItsWay ? null : retryDelayMs(failures.current, retryBaseMs, retryMaxMs);
      }
    },
    [client, lookAtModels, pollIntervalMs, retryBaseMs, retryMaxMs],
  );

  const askNow = useRepeated(ask);
  const refresh = useCallback(async () => {
    await askNow();
    return latest.current;
  }, [askNow]);

  // The list can have been looked at since, for another reason. What it says counts at once: otherwise the page would claim
  // for a moment that a model is still coming in whose import has just been stopped.
  const hasEnded =
    known.status === 'ready' &&
    known.onItsWay &&
    known.download.phase === 'received' &&
    !isStillToCome(known.download, list, known.earlier);
  return { view: hasEnded ? { ...known, onItsWay: false } : known, refresh };
}
