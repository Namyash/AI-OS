import { formatSize } from '../../components/formatSize';
import type { StateMarkKind } from '../../components/StateMark';
import { ApiError } from '../../services/api-error';
import type { Assistant } from '../../services/assistant';
import { FileChangedError, type Repository } from '../../services/downloads';
import type { Fit, Importing, Model } from '../../services/models';
import type { EntryState } from './ModelEntry';

/** The mark that goes with whether a model fits. `null`: that cannot be said, and the words beside it say why. */
export function fitMark(fit: Fit): StateMarkKind {
  switch (fit) {
    case 'fits':
    case 'tight':
      return 'solid';
    case 'too large':
      return 'barred';
    case null:
      return 'slashed';
  }
}

/** The day a model came, in words. */
export function formatDay(milliseconds: number): string {
  return new Date(milliseconds).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
}

/** Several facts as one text. Where that takes more than a line, it breaks between two of them and not within one. */
export function joinFacts(...facts: string[]): string {
  return facts.map((fact) => fact.replaceAll(' ', '\u00a0')).join(', ');
}

/** The facts about a model that is here. How it did when it was tried is one of them, once that is known. */
export function describeModel({ file, size_bytes, added_at, tasks }: Model): string {
  const facts = [file, formatSize(size_bytes), `here since ${formatDay(added_at)}`];
  return joinFacts(...facts, ...(tasks ? [`understood ${tasks.right} of ${tasks.asked} test tasks`] : []));
}

/** A checksum in groups of four, so that it can be compared by eye. */
export function groupChecksum(sha256: string): string {
  return sha256.replace(/(.{4})(?=.)/g, '$1 ');
}

/** What to call one of several: its name, and its file as well when another one has the same name. */
export function nameAmong(names: readonly string[], name: string, file: string): string {
  return names.filter((one) => one === name).length > 1 ? `${name} (${file})` : name;
}

/**
 * How it stands with the model that is in use. Whether it would fit says nothing any more: it takes its memory already. That it
 * cannot be deleted now is said here, because the button for it is not there.
 */
export function describeUse({ state, message }: Assistant): EntryState {
  const first = 'To delete it, stop using it first.';
  switch (state) {
    case 'loading':
      return { mark: 'dashed', words: `Being loaded. ${message || 'This can take some minutes.'} ${first}` };
    case 'ready':
      return { mark: 'solid', words: `In use. ${first}` };
    default:
      return { mark: 'slashed', words: `${message || 'It could not be loaded.'} ${first}` };
  }
}

export function describeLicence(licence: string | null): string {
  return licence === null || licence.trim() === '' ? 'No licence named' : `Licence ${licence}`;
}

export function describeRepository({ licence, downloads }: Repository): string {
  const times = downloads === 1 ? 'once' : `${downloads.toLocaleString('en-GB')} times`;
  return joinFacts(describeLicence(licence), `downloaded ${times}`);
}

/** For failures that say what they are, but bring no sentence for a person. */
const SENTENCES: Readonly<Record<string, string>> = {
  model_store_busy: 'Another model is being brought in. Wait until it is here.',
  assistant_busy: 'An answer is being written. Wait until it is complete, or stop it.',
  download_busy: 'Another model is being downloaded. Wait until it is here, or stop it.',
  download_unavailable: 'The download service does not answer. Try again in a moment.',
};

/**
 * What to say when something the person asked for was not done. A refusal brings a sentence of its own. `otherwise` is for
 * the rest: most of the time nobody has answered at all.
 */
export function describeRefusal(error: unknown, otherwise: string): string {
  if (error instanceof FileChangedError) {
    return 'huggingface.co has another version of this file by now. Give this one up, and search for it again.';
  }
  if (error instanceof ApiError) {
    if (error.detail !== null) {
      return error.detail;
    }
    if (error.kind === 'unauthorized') {
      return 'This window has no valid session with the assistant service.';
    }
    if (error.code !== null && Object.hasOwn(SENTENCES, error.code)) {
      return SENTENCES[error.code] ?? otherwise;
    }
  }
  return otherwise;
}

/** How bringing a model in has ended. */
export function describeEnd({ phase, name, compared, message }: Importing): string {
  switch (phase) {
    case 'done':
      return compared
        ? `${name} is here. Its checksum matches the one on the disc.`
        : `${name} is here. The disc had no checksum to compare it with.`;
    case 'failed':
      return `${name} was not brought in. ${message}`;
    case 'stopped':
      return `Stopped. Nothing of ${name} was kept.`;
    default:
      return '';
  }
}
