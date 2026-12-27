import { memo, useEffect, useRef, useState } from 'react';
import { formatSize } from '../../components/formatSize';
import { useAttempt } from '../../hooks/useAttempt';
import type { Assistant } from '../../services/assistant';
import type { Model } from '../../services/models';
import { ActionButton } from './ActionButton';
import { AskFirst } from './AskFirst';
import { ModelEntry } from './ModelEntry';
import { Note } from './Note';
import { describeRefusal, describeUse, fitMark, formatDay, groupChecksum, joinFacts, nameAmong } from './wording';

interface ModelListProps {
  models: readonly Model[];
  /** Which model is in use; `null` as long as nobody has said. */
  assistant: Assistant | null;
  /** Both reject when it was refused, or when nobody answered. */
  onUse: (file: string) => Promise<void>;
  onStopUsing: () => Promise<void>;
  /** Deletes the model and shows the new list. Rejects when it was not deleted. */
  onDelete: (model: Model) => Promise<void>;
}

/** The models on this computer, and which of them is in use. */
export const ModelList = memo(function ModelList({ models, assistant, onUse, onStopUsing, onDelete }: ModelListProps) {
  const heading = useFocusWhenOneIsGone(models);
  // One change at a time for the whole list, because only one model can be in use. Why the last one was refused is shown with
  // the model it was about, until something else is tried or comes about: an answer can get lost although it was a yes.
  const { busy, problem, run } = useAttempt();
  const [asked, setAsked] = useState({ about: '', situation: '' });
  const situation = `${assistant?.state} ${assistant?.model?.file}`;

  const change = (model: Model, action: () => Promise<void>) => {
    setAsked({ about: model.file, situation });
    void run(action, (error) => describeRefusal(error, 'The assistant service did not answer. Try again in a moment.'));
  };

  return (
    <section aria-labelledby="models-here" className="models__section">
      <h3 id="models-here" ref={heading} className="models__heading" tabIndex={-1}>
        On this computer
      </h3>
      {assistant?.state === 'unavailable' && models.length > 0 && (
        <Note mark="slashed">No model can be used at the moment. {assistant.message}</Note>
      )}
      {models.length === 0 ? (
        <Note mark="ring">No model yet.</Note>
      ) : (
        <ul className="models__list well">
          {models.map((model) => (
            <LocalModel
              key={model.file}
              model={model}
              name={nameAmong(
                models.map(({ name }) => name),
                model.name,
                model.file,
              )}
              use={assistant?.model?.file === model.file ? assistant : null}
              busy={busy}
              problem={asked.about === model.file && asked.situation === situation ? problem : null}
              onUse={() => change(model, () => onUse(model.file))}
              onStopUsing={() => change(model, onStopUsing)}
              onDelete={() => onDelete(model)}
            />
          ))}
        </ul>
      )}
    </section>
  );
});

/** A model can disappear with the button that had the focus. Then the heading of the list takes it, or it would be nowhere. */
function useFocusWhenOneIsGone(models: readonly Model[]) {
  const heading = useRef<HTMLHeadingElement>(null);
  const before = useRef(models);
  useEffect(() => {
    const isHere = (file: string) => models.some((model) => model.file === file);
    if (before.current.some(({ file }) => !isHere(file)) && document.activeElement === document.body) {
      heading.current?.focus({ preventScroll: true });
    }
    before.current = models;
  }, [models]);
  return heading;
}

interface LocalModelProps {
  model: Model;
  /** What to call it so that nobody can mistake it for another one. */
  name: string;
  /** What the assistant says, when it is about this model. */
  use: Assistant | null;
  busy: boolean;
  problem: string | null;
  onUse: () => void;
  onStopUsing: () => void;
  onDelete: () => Promise<void>;
}

function LocalModel({ model, name, use, busy, problem, onUse, onStopUsing, onDelete }: LocalModelProps) {
  const first = useRef<HTMLButtonElement>(null);
  const isLoaded = use?.state === 'loading' || use?.state === 'ready';
  return (
    <ModelEntry
      name={model.name}
      facts={joinFacts(model.file, formatSize(model.size_bytes), `here since ${formatDay(model.added_at)}`)}
      state={use === null ? { mark: fitMark(model.fit), words: model.message } : describeUse(use)}
      problem={problem}
    >
      {/* One button that changes: it keeps the focus. */}
      {(isLoaded || model.context_length !== null) && (
        <ActionButton
          ref={first}
          look={isLoaded ? undefined : 'primary'}
          busy={busy}
          aria-label={`${isLoaded ? 'Stop using' : 'Use'} ${name}`}
          onPress={isLoaded ? onStopUsing : onUse}
        >
          {isLoaded ? 'Stop using' : 'Use'}
        </ActionButton>
      )}
      {use !== null && !isLoaded && (
        <ActionButton
          busy={busy}
          aria-label={`Stop using ${name}`}
          onPress={() => {
            onStopUsing();
            first.current?.focus(); // this button goes away
          }}
        >
          Stop using
        </ActionButton>
      )}
      {use === null && (
        <AskFirst
          button="Delete"
          buttonName={`Delete ${name}`}
          question={`Delete ${name}?`}
          yes="Delete it"
          no="Keep it"
          danger
          onYes={onDelete}
          describe={(error) => describeRefusal(error, 'It could not be deleted. Try again in a moment.')}
        />
      )}
      {model.sha256 !== null && (
        <details className="model__more">
          <summary>Checksum</summary>
          <p>
            SHA-256, to compare with what the publisher of the model says:
            <code>{groupChecksum(model.sha256)}</code>
          </p>
        </details>
      )}
    </ModelEntry>
  );
}
