import { ScrollArea } from '../../components/ScrollArea';
import type { ModelStatus } from '../model/modelStatus';
import './conversation.css';
import { Composer } from './Composer';
import { EmptyState } from './EmptyState';

/** The primary surface. There are no messages yet, so the empty state fills the pane above the composer. */
export function ConversationView({ model }: { model: ModelStatus }) {
  return (
    <main className="conversation" aria-label="Conversation">
      <div className="sheet glass">
        <ScrollArea>
          <EmptyState />
        </ScrollArea>
      </div>
      <Composer disabledReason={model.messagingReason} />
    </main>
  );
}
