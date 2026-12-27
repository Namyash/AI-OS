import { type FormEvent, memo, useCallback, useEffect, useId, useRef, useState } from 'react';
import { formatSize } from '../../components/formatSize';
import type { DownloadView } from '../../hooks/useDownload';
import type { ApiClient } from '../../services/api-client';
import {
  type DownloadRequest,
  type FileThere,
  fetchFiles,
  type Repository,
  type RepositoryFiles,
  searchRepositories,
} from '../../services/downloads';
import { ActionButton } from './ActionButton';
import { AskFirst } from './AskFirst';
import { ModelEntry } from './ModelEntry';
import { Note } from './Note';
import { useInSight } from './useInSight';
import { describeLicence, describeRefusal, describeRepository } from './wording';

interface FindingProps {
  client: ApiClient;
  /** Whether a model is on its way in already: they come one after the other. */
  busy: boolean;
  /** Begins the download the person has just allowed. Rejects when it was not begun. */
  onDownload: (request: DownloadRequest) => Promise<void>;
}

/**
 * Finding a model on huggingface.co and allowing its download. All of this goes out to the internet, so nothing happens by
 * itself: each step is a button, and beside it stands what it does. The last question is the permission.
 */
export const InternetSection = memo(function InternetSection({
  service,
  ...rest
}: FindingProps & { service: DownloadView['status'] }) {
  return (
    <section aria-labelledby="models-on-the-internet" className="models__section">
      <h3 id="models-on-the-internet" className="models__heading">
        From the internet
      </h3>
      {service === 'unavailable' ? (
        <Note mark="slashed">Nothing can be downloaded at the moment: the download service does not answer.</Note>
      ) : (
        <Search {...rest} />
      )}
    </section>
  );
});

/** What huggingface.co was asked, and what came of it. */
type Answer<T> =
  | { status: 'none' }
  | { status: 'asking' }
  | { status: 'failed'; words: string }
  | { status: 'ready'; reply: T };

/** Asks one question at a time. Another one, `forget`, or leaving the page ends the one before. */
function useQuestion<T>() {
  const [answer, setAnswer] = useState<Answer<T>>({ status: 'none' });
  const last = useRef<AbortController | null>(null);
  useEffect(() => () => last.current?.abort(), []);

  const ask = useCallback(async (question: (signal: AbortSignal) => Promise<T>): Promise<void> => {
    last.current?.abort();
    const request = new AbortController();
    last.current = request;
    const show = (now: Answer<T>) => request.signal.aborted || setAnswer(now);
    show({ status: 'asking' });
    try {
      show({ status: 'ready', reply: await question(request.signal) });
    } catch (error) {
      const words = describeRefusal(error, 'huggingface.co could not be asked. Try again in a moment.');
      show({ status: 'failed', words });
    }
  }, []);

  const forget = useCallback(() => {
    last.current?.abort();
    setAnswer({ status: 'none' });
  }, []);

  return { answer, ask, forget };
}

interface Found {
  words: string;
  repositories: Repository[];
}

function Search({ client, ...rest }: FindingProps) {
  const fieldId = useId();
  const hintId = useId();
  const [words, setWords] = useState('');
  const { answer, ask } = useQuestion<Found>();
  const box = useInSight<HTMLDivElement>(answer.status !== 'none' && answer);
  const wanted = words.trim();

  const search = (event: FormEvent) => {
    event.preventDefault();
    if (wanted !== '' && answer.status !== 'asking') {
      void ask(async (signal) => ({
        words: wanted,
        repositories: await searchRepositories(client, wanted, signal),
      }));
    }
  };

  return (
    <>
      <p id={hintId} className="models__help">
        A search asks huggingface.co, a public collection of models, for the words you type. Nothing else is sent, and
        nothing is downloaded before you have agreed to it.
      </p>
      <div ref={box} className="models__section">
        <form className="models__search" onSubmit={search}>
          <label className="field__label" htmlFor={fieldId}>
            Search for a model
          </label>
          <input
            id={fieldId}
            className="field__input"
            value={words}
            onChange={(event) => setWords(event.target.value)}
            aria-describedby={hintId}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={100}
          />
          <button type="submit" className="button" disabled={wanted === ''} aria-disabled={answer.status === 'asking'}>
            Search
          </button>
        </form>
        {answer.status === 'asking' && <Note mark="dashed">Asking huggingface.co.</Note>}
        {answer.status === 'failed' && (
          <Note mark="slashed" urgent>
            {answer.words}
          </Note>
        )}
        {answer.status === 'ready' && <Results client={client} {...answer.reply} {...rest} />}
      </div>
    </>
  );
}

function Results({ words, repositories, ...rest }: Found & FindingProps) {
  if (repositories.length === 0) {
    return <Note mark="ring">{`Nothing was found for “${words}”. Try fewer words.`}</Note>;
  }
  return (
    <>
      <Note mark="solid">{`Shown for “${words}”: ${repositories.length}, the most downloaded first.`}</Note>
      <ul className="models__list well" aria-label="Found on huggingface.co">
        {repositories.map((repository) => (
          <RepositoryEntry key={repository.id} repository={repository} {...rest} />
        ))}
      </ul>
    </>
  );
}

/** One result. Showing its files asks huggingface.co once more, but only when somebody presses the button for it. */
function RepositoryEntry({ client, repository, ...rest }: { repository: Repository } & FindingProps) {
  const { id, gated } = repository;
  const { answer, ask, forget } = useQuestion<RepositoryFiles>();
  const isOpen = answer.status !== 'none';
  const line = useInSight<HTMLLIElement>(isOpen && answer);
  const word = isOpen ? 'Hide' : 'Show';
  return (
    <ModelEntry
      ref={line}
      name={id}
      facts={describeRepository(repository)}
      state={
        gated
          ? { mark: 'barred', words: 'It needs an account at huggingface.co, so it cannot be downloaded here.' }
          : undefined
      }
    >
      {!gated && (
        <ActionButton
          aria-label={`${word} files of ${id}`}
          onPress={() => (isOpen ? forget() : void ask((signal) => fetchFiles(client, id, signal)))}
        >
          {word} files
        </ActionButton>
      )}
      {isOpen && (
        <div className="model__files">
          <Files answer={answer} {...rest} />
        </div>
      )}
    </ModelEntry>
  );
}

function Files({ answer, ...rest }: { answer: Answer<RepositoryFiles> } & Omit<FindingProps, 'client'>) {
  switch (answer.status) {
    case 'ready':
      return answer.reply.files.length === 0 ? (
        <Note mark="ring">There is no file in it that can be used here.</Note>
      ) : (
        <>
          <p className="visually-hidden" role="status">
            Files: {answer.reply.files.length}
          </p>
          <ul className="models__list" aria-label={`Files of ${answer.reply.repository}`}>
            {answer.reply.files.map((file) => (
              <FileEntry key={file.file} file={file} from={answer.reply} {...rest} />
            ))}
          </ul>
        </>
      );
    case 'failed':
      return (
        <Note mark="slashed" urgent>
          {answer.words}
        </Note>
      );
    default:
      return <Note mark="dashed">Asking huggingface.co for its files.</Note>;
  }
}

interface FileEntryProps extends Omit<FindingProps, 'client'> {
  file: FileThere;
  from: RepositoryFiles;
}

function FileEntry({ file, from, busy, onDownload }: FileEntryProps) {
  const { repository, revision, licence } = from;
  const { file: name, size_bytes, sha256, reason, message } = file;
  const size = formatSize(size_bytes);
  return (
    <ModelEntry
      name={name}
      facts={size}
      state={message === '' ? undefined : { mark: reason === null ? 'ring' : 'barred', words: message }}
    >
      {reason === null && (
        <AskFirst
          button="Choose"
          buttonName={`Choose ${name}`}
          disabled={busy}
          question={`Download ${name}?`}
          yes="Download"
          no="Not now"
          onYes={() => onDownload({ repository, revision, file: name, size_bytes, sha256 })}
          describe={(error) => describeRefusal(error, 'The download service did not answer. Try again in a moment.')}
        >
          <p className="model__terms">
            {size}. {describeLicence(licence)}. From {repository} at huggingface.co.
          </p>
        </AskFirst>
      )}
    </ModelEntry>
  );
}
