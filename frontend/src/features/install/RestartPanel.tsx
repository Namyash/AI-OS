import { useState } from 'react';
import { StateMark } from '../../components/StateMark';
import type { ApiClient } from '../../services/api-client';
import { requestRestart } from '../../services/install';
import { useAttempt } from './useAttempt';

/** After the recovery key is confirmed: remove the medium, then restart. */
export function RestartPanel({ client }: { client: ApiClient }) {
  const [restarting, setRestarting] = useState(false);
  const { busy, problem, run } = useAttempt();

  const restart = () =>
    run(async () => {
      await requestRestart(client);
      setRestarting(true);
    }, 'The restart was not accepted. Restart the computer by hand.');

  return (
    <>
      <p className="install-step__intro">
        Remove the installation medium (the disc, or the virtual disc in the virtual machine's settings), then restart.
      </p>
      {restarting ? (
        <p className="install-note" role="status">
          <StateMark kind="dashed" />
          Restarting.
        </p>
      ) : (
        <div className="install-actions">
          <button type="button" className="install-button" onClick={() => void restart()} disabled={busy}>
            Restart now
          </button>
        </div>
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
