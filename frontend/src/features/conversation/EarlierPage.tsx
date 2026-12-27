import { useEffect, useRef } from 'react';
import { PageLayout } from '../../components/PageLayout';
import { StateMark } from '../../components/StateMark';
import { useAttempt } from '../../hooks/useAttempt';
import { useConversations } from '../../hooks/useConversations';
import type { ApiClient } from '../../services/api-client';
import {
  type Conversation,
  deleteConversation,
  fetchConversation,
  type StoredConversation,
} from '../../services/conversations';
import { ActionButton } from '../model/ActionButton';
import { AskFirst } from '../model/AskFirst';
import './conversation.css';
import { formatMoment } from './wording';

interface EarlierPageProps {
  client: ApiClient;
  onOpen: (conversation: StoredConversation) => void;
  /** To be told which one is gone: it may be the one that was on the screen. */
  onDeleted: (id: string) => void;
  onBack: () => void;
}

/** The earlier conversations, the newest first: to open one again, or to delete it. */
export function EarlierPage({ client, onOpen, onDeleted, onBack }: EarlierPageProps) {
  const { view, refresh } = useConversations(client);
  const list = useRef<HTMLElement>(null);
  /** Ends with the page: a conversation that is still on its way then is not wanted any more. */
  const lifetime = useRef<AbortController>(null);
  useEffect(() => {
    const own = new AbortController();
    lifetime.current = own;
    return () => own.abort();
  }, []);

  const openOne = async ({ id }: Conversation) => {
    const signal = lifetime.current?.signal;
    const stored = await fetchConversation(client, id, signal);
    if (!signal?.aborted) {
      onOpen(stored);
    }
  };

  const deleteOne = async ({ id }: Conversation) => {
    const pressed = document.activeElement;
    await deleteConversation(client, id);
    onDeleted(id);
    await refresh();
    // The button that was pressed goes away with its conversation. Whoever has gone on to another one stays there.
    if (document.activeElement === pressed || document.activeElement === document.body) {
      list.current?.focus();
    }
  };

  return (
    <main className="sheet glass" aria-label="Earlier conversations">
      <PageLayout
        title="Earlier conversations"
        icon="conversation"
        actions={
          <button type="button" className="button" onClick={onBack}>
            Back
          </button>
        }
      >
        {view.status === 'loading' && (
          <p className="note" role="status">
            <StateMark kind="dashed" />
            Looking for earlier conversations.
          </p>
        )}
        {view.status === 'failed' && (
          <p className="note note--attention" role="alert">
            <StateMark kind="slashed" />
            The conversations could not be listed. This page keeps asking.
          </p>
        )}
        {view.status === 'ready' && (
          <section ref={list} className="earlier" aria-label="All conversations, the newest first" tabIndex={-1}>
            {view.conversations.length === 0 ? (
              <p className="note">
                <StateMark kind="ring" />
                No conversation yet.
              </p>
            ) : (
              <ul className="earlier__list well">
                {view.conversations.map((conversation) => (
                  <EarlierConversation
                    key={conversation.id}
                    conversation={conversation}
                    onOpen={() => openOne(conversation)}
                    onDelete={() => deleteOne(conversation)}
                  />
                ))}
              </ul>
            )}
          </section>
        )}
      </PageLayout>
    </main>
  );
}

interface EarlierConversationProps {
  conversation: Conversation;
  /** Both reject when it did not work. */
  onOpen: () => Promise<void>;
  onDelete: () => Promise<void>;
}

function EarlierConversation({ conversation: { title, updated_at }, onOpen, onDelete }: EarlierConversationProps) {
  const { busy, problem, run } = useAttempt();
  return (
    <li className="earlier__conversation">
      <div className="earlier__about">
        <p className="earlier__title">{title}</p>
        <p className="earlier__moment">{formatMoment(updated_at)}</p>
      </div>
      <ActionButton
        busy={busy}
        aria-label={`Open ${title}`}
        onPress={() => void run(onOpen, 'It could not be opened. Try again in a moment.')}
      >
        Open
      </ActionButton>
      <AskFirst
        button="Delete"
        buttonName={`Delete ${title}`}
        question="Delete this conversation?"
        yes="Delete it"
        no="Keep it"
        danger
        onYes={onDelete}
        describe={() => 'It could not be deleted. Try again in a moment.'}
      />
      {problem !== null && (
        <p className="earlier__problem note note--attention" role="alert">
          <StateMark kind="slashed" />
          {problem}
        </p>
      )}
    </li>
  );
}
