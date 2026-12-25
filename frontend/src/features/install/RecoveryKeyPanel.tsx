import { useId, useState } from 'react';
import { StateMark } from '../../components/StateMark';
import type { ApiClient } from '../../services/api-client';
import { acknowledgeRecoveryKey, revealRecoveryKey } from '../../services/install';
import { useAttempt } from './useAttempt';
import { useFocusWhenShown } from './useFocusWhenShown';

interface RecoveryKeyPanelProps {
  client: ApiClient;
  refresh: () => Promise<void>;
}

function RecoveryKey({ value }: { value: string }) {
  const box = useFocusWhenShown<HTMLFieldSetElement>();
  return (
    <fieldset ref={box} tabIndex={-1} className="recovery-key">
      <legend className="visually-hidden">Recovery key</legend>
      <code>{value}</code>
    </fieldset>
  );
}

/**
 * Shows the recovery key on request and takes the user's word that it has been kept.
 *
 * The key lives only in this component's state, and this component exists only while the installer says the key is
 * waiting to be confirmed. Once the installer says it is confirmed, the parent stops rendering this, and React drops the
 * state with it: the page does not need to remember to forget the key.
 */
export function RecoveryKeyPanel({ client, refresh }: RecoveryKeyPanelProps) {
  const savedId = useId();
  const [key, setKey] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const { busy, problem, run } = useAttempt();

  const show = () =>
    run(async () => setKey(await revealRecoveryKey(client)), 'The recovery key could not be shown. Try again.');
  const confirm = () =>
    run(async () => {
      await acknowledgeRecoveryKey(client);
      await refresh();
    }, 'The confirmation did not go through. Try again.');

  return (
    <>
      <p className="install-step__intro">
        The recovery key opens the disk if the passphrase is forgotten. Write it down and keep it apart from this
        computer. Once you confirm, it cannot be shown again.
      </p>
      {key === null ? (
        <div className="install-actions">
          <button type="button" className="install-button" onClick={() => void show()} disabled={busy}>
            Show the recovery key
          </button>
        </div>
      ) : (
        <>
          <RecoveryKey value={key} />
          <div className="install-field install-field--check">
            <input id={savedId} type="checkbox" checked={saved} onChange={(event) => setSaved(event.target.checked)} />
            <label htmlFor={savedId}>I have written the recovery key down and kept it safe.</label>
          </div>
          <div className="install-actions">
            <button type="button" className="install-button" onClick={() => void confirm()} disabled={!saved || busy}>
              Continue
            </button>
          </div>
        </>
      )}
      {problem !== null && (
        <p className="install-note install-note--attention" role="alert">
          <StateMark kind="slashed" />
          {problem}
        </p>
      )}
    </>
  );
}
