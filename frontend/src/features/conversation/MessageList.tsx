import { Fragment, memo, type RefObject } from 'react';
import { ScrollArea } from '../../components/ScrollArea';
import type { Answer } from '../../hooks/useConversation';
import type { Message } from '../../services/conversations';
import { MessageEntry } from './MessageEntry';
import { describeLeftOut, type Progress } from './wording';

interface MessageListProps {
  area: RefObject<HTMLDivElement | null>;
  /** What the conversation is called. */
  title: string;
  messages: readonly Message[];
  problems: Readonly<Record<string, string>>;
  leftOut: number;
  /** The answer that is being written in this conversation, and by which model. */
  answer: Answer | null;
  model: string | null;
}

function progressOf({ text, thinking }: Answer): Progress {
  if (text !== '') {
    return 'writing';
  }
  return thinking ? 'thinking' : 'reading';
}

/** The messages of a conversation, the oldest first. */
export const MessageList = memo(function MessageList({
  area,
  title,
  messages,
  problems,
  leftOut,
  answer,
  model,
}: MessageListProps) {
  const lastQuestion = messages.findLast(({ role }) => role === 'user')?.id;
  const entryOf = ({ id, role, model_name, content }: Omit<Message, 'state' | 'created_at'>, progress: Progress) => (
    <Fragment key={id}>
      {leftOut > 0 && id === lastQuestion && <li className="messages__left-out">{describeLeftOut(leftOut)}</li>}
      <MessageEntry
        author={role}
        model={model_name}
        content={content}
        progress={progress}
        problem={problems[id] ?? ''}
      />
    </Fragment>
  );
  const entries = messages.map((message) => entryOf(message, message.state));
  if (answer !== null) {
    // An entry like the others, so that it stays the element that is drawn already when the answer is finished.
    const { id, text } = answer;
    entries.push(entryOf({ id, role: 'assistant', model_name: model, content: text }, progressOf(answer)));
  }
  return (
    <ScrollArea area={area} label={title}>
      <ol className="messages">{entries}</ol>
    </ScrollArea>
  );
});
