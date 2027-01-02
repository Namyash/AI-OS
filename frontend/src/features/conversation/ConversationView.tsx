import { useEffect, useRef } from 'react';
import { ScrollArea } from '../../components/ScrollArea';
import { type ConversationControls, isAnswerHere } from '../../hooks/useConversation';
import { useFollowEnd } from '../../hooks/useFollowEnd';
import type { Assistant } from '../../services/assistant';
import { describeTalking } from '../model/modelStatus';
import { Composer } from './Composer';
import './conversation.css';
import { EmptyState } from './EmptyState';
import { MessageList } from './MessageList';
import { canBeSent, describeBox, describeFinished } from './wording';

interface ConversationViewProps {
  assistant: Assistant;
  controls: ConversationControls;
  onOpenModels: () => void;
  onOpenEarlier: () => void;
  onOpenTasks?: () => void;
  onOpenMemory?: () => void;
  onOpenSecurity?: () => void;
  onOpenFiles?: () => void;
  onOpenSettings?: () => void;
  onOpenLock?: () => void;
  lockEnabled?: boolean;
  onLockNow?: () => void;
}

/** The primary surface: the messages, or what comes first when there are none, and the message box below them. */
export function ConversationView({
  assistant,
  controls,
  onOpenModels,
  onOpenEarlier,
  onOpenTasks,
  onOpenMemory,
  onOpenSecurity,
  onOpenFiles,
  onOpenSettings,
  onOpenLock,
  lockEnabled = false,
  onLockNow,
}: ConversationViewProps) {
  const { talk, write, send, stop, open } = controls;
  const { answer, conversation, finished, messages } = talk;
  const isEmpty = messages.length === 0;
  const answerHere = isAnswerHere(talk) ? answer : null;
  const talking = describeTalking(assistant);
  const writable = assistant.state === 'ready' && answer === null;

  const box = useRef<HTMLTextAreaElement>(null);
  const area = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const { follow, isFollowing } = useFollowEnd(area, !isEmpty);

  // The view has appeared, or another conversation on it: the focus goes to the message box, or to what there is to read
  // when nothing can be written. The first Tab from there reaches the first control.
  // biome-ignore lint/correctness/useExhaustiveDependencies: `screen` is not used in here, it is the reason to do it again
  useEffect(() => {
    const places = [box.current, area.current, heading.current];
    places.find((place) => place !== null && !place.matches(':disabled'))?.focus({ preventScroll: true });
  }, [talk.screen]);

  // A model is ready, or an answer has ended: now one can write. Whoever has gone on to something else stays there, and so
  // does whoever has scrolled up to read.
  useEffect(() => {
    const now = document.activeElement;
    const waits = now === document.body || now === heading.current || (now === area.current && isFollowing());
    if (writable && waits) {
      box.current?.focus({ preventScroll: true });
    }
  }, [writable, isFollowing]);

  // The backend has taken the message. The box that had the focus is off now, and with the area the answer can be scrolled.
  const answerId = answerHere?.id ?? '';
  useEffect(() => {
    if (answerId === '') {
      return;
    }
    follow();
    if (document.activeElement === document.body || document.activeElement === box.current) {
      area.current?.focus({ preventScroll: true });
    }
  }, [answerId, follow]);

  return (
    <main className="conversation" aria-label="Conversation">
      <div className="sheet glass">
        <span className="conversation__ring" />
        {isEmpty ? (
          <ScrollArea>
            <EmptyState heading={heading} talking={talking} onOpenModels={onOpenModels} />
          </ScrollArea>
        ) : (
          <MessageList
            area={area}
            title={conversation?.title ?? 'Messages'}
            messages={messages}
            problems={talk.problems}
            leftOut={talk.leftOut}
            answer={answerHere}
            model={assistant.model?.name ?? null}
          />
        )}
      </div>
      <Composer
        box={box}
        draft={talk.draft}
        onWrite={write}
        writable={writable}
        sendable={canBeSent(talk.draft)}
        onSend={() => void send()}
        onStop={answer?.contact === 'ok' ? () => void stop() : null}
        remark={describeBox(talk, assistant)}
      >
        <div className="composer__ways">
          {!(isEmpty && talking.needsModel) && (
            <button type="button" className="button button--small" onClick={onOpenModels}>
              Models
            </button>
          )}
          <button type="button" className="button button--small" onClick={onOpenEarlier}>
            Earlier conversations
          </button>
          {onOpenTasks !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenTasks}>
              Tasks
            </button>
          )}
          {onOpenMemory !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenMemory}>
              Memory
            </button>
          )}
          {onOpenSecurity !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenSecurity}>
              Security
            </button>
          )}
          {onOpenFiles !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenFiles}>
              Files
            </button>
          )}
          {onOpenSettings !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenSettings}>
              Settings
            </button>
          )}
          {onOpenLock !== undefined && (
            <button type="button" className="button button--small" onClick={onOpenLock}>
              Screen lock
            </button>
          )}
          {lockEnabled && onLockNow !== undefined && (
            <button type="button" className="button button--small" onClick={onLockNow}>
              Lock
            </button>
          )}
          {!isEmpty && (
            <button type="button" className="button button--small" onClick={() => open(null)}>
              New conversation
            </button>
          )}
        </div>
      </Composer>
      {/* A screen reader reads an answer once, when it is finished, and not every word as it comes. */}
      <p className="visually-hidden" role="status">
        {finished !== null && describeFinished(finished, talk.problems[finished.id] ?? '')}
      </p>
    </main>
  );
}
