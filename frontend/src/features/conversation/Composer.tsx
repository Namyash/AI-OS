import { type KeyboardEvent, type ReactNode, type RefObject, useId } from 'react';
import { StateMark } from '../../components/StateMark';
import type { Remark } from './wording';

interface ComposerProps {
  box: RefObject<HTMLTextAreaElement | null>;
  draft: string;
  onWrite: (draft: string) => void;
  /** Whether a message can be written now. When not, the box is disabled for real, and `remark` says why. */
  writable: boolean;
  /** Whether what stands in the box can be sent. */
  sendable: boolean;
  onSend: () => void;
  /** Ends the answer that is being written; `null` when there is none that could be stopped. */
  onStop: (() => void) | null;
  /** What stands beside the box. */
  remark: Remark;
  /** Where one can go from here. */
  children: ReactNode;
}

/** The message box, with the button that sends, or stops the answer, and a line that says how it stands. */
export function Composer({ box, draft, onWrite, writable, sendable, onSend, onStop, remark, children }: ComposerProps) {
  const remarkId = useId();

  const onKeyDown = (event: KeyboardEvent) => {
    // While a word is put together from several keys (Chinese, for example), Enter ends the word and not the message.
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) {
      return;
    }
    event.preventDefault();
    if (sendable) {
      onSend();
    }
  };

  return (
    <div className="composer glass">
      <span className="conversation__ring" />
      <div className="composer__field">
        <textarea
          ref={box}
          className="composer__input"
          aria-label="Message"
          aria-describedby={remarkId}
          placeholder="Message the assistant"
          rows={1}
          value={draft}
          disabled={!writable}
          onChange={(event) => onWrite(event.target.value)}
          onKeyDown={onKeyDown}
        />
        {onStop === null ? (
          <button
            key="send"
            className="button button--primary composer__send"
            type="button"
            disabled={!writable || !sendable}
            onClick={onSend}
          >
            Send
          </button>
        ) : (
          <button
            key="stop"
            className="button composer__send"
            type="button"
            // It stands where "Send" stood a moment ago: the second press of a double click is not meant for it.
            onClick={(event) => event.detail < 2 && onStop()}
          >
            Stop
          </button>
        )}
      </div>
      <div className="composer__line">
        <p
          key={remark.urgent ? 'problem' : 'remark'} // a new element, so that a screen reader says it at once
          id={remarkId}
          className={remark.urgent ? 'composer__remark note--attention' : 'composer__remark'}
          role={remark.urgent ? 'alert' : undefined}
        >
          {remark.mark !== null && <StateMark kind={remark.mark} />}
          {remark.words}
        </p>
        {children}
      </div>
    </div>
  );
}
