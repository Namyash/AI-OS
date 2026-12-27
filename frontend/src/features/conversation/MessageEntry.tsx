import { memo } from 'react';
import { Orb } from '../../components/Orb';
import { StateMark } from '../../components/StateMark';
import type { Message } from '../../services/conversations';
import { partsOf } from './messageParts';
import { describeAnswer, nameOfAuthor, type Progress, type Remark } from './wording';

interface MessageEntryProps {
  author: Message['role'];
  model: string | null;
  content: string;
  progress: Progress;
  /** Why it ended early, as the backend said it; empty when it did not say. */
  problem: string;
}

/**
 * One message of a conversation: what the person wrote stands in a well at the right, what the model wrote on the pane.
 *
 * It is drawn again only when something about it has changed. While an answer grows that is the last message alone, however
 * long the conversation is.
 */
export const MessageEntry = memo(function MessageEntry({
  author,
  model,
  content,
  progress,
  problem,
}: MessageEntryProps) {
  const mine = author === 'user';
  const end = mine ? null : describeAnswer(progress, problem);
  return (
    <li className={mine ? 'message message--mine well' : 'message'}>
      <p className={mine ? 'visually-hidden' : 'message__author'}>
        {!mine && <Orb size="mark" />}
        {nameOfAuthor(author, model)}
      </p>
      <MessageText content={content} />
      {end !== null && <EndOfAnswer {...end} />}
    </li>
  );
});

/**
 * The words of a message, as text and never as HTML: an answer was written by a model, which may repeat what a stranger has
 * told it. Every line is an element of its own, so that a new word at the end moves nothing but its own line.
 */
function MessageText({ content }: { content: string }) {
  // Nothing is ever put in between, so a part and a line are known by where they stand.
  return partsOf(content).map((part, place) =>
    part.kind === 'code' ? (
      // biome-ignore lint/suspicious/noArrayIndexKey: see above
      <pre key={place} className="message__code">
        <code>{part.text}</code>
      </pre>
    ) : (
      // biome-ignore lint/suspicious/noArrayIndexKey: see above
      <div key={place} className="message__text">
        {part.lines.map((line, number) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: see above
          <p key={number}>{line}</p>
        ))}
      </div>
    ),
  );
}

function EndOfAnswer({ mark, words, urgent }: Remark) {
  return (
    <p className={urgent ? 'message__end note note--attention' : 'message__end note'}>
      {mark !== null && <StateMark kind={mark} />}
      {words}
    </p>
  );
}
