import { useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import { StateMark } from '../../components/StateMark';
import { useAttempt } from '../../hooks/useAttempt';
import type { ApiClient } from '../../services/api-client';
import { requestRestart } from '../../services/install';

/** After the recovery key is confirmed: remove the medium, then restart. */
export function RestartStep({ client }: { client: ApiClient }) {
  const [restarting, setRestarting] = useState(false);
  const { busy, problem, run } = useAttempt();

  const restart = () =>
    run(async () => {
      await requestRestart(client);
      setRestarting(true);
    }, 'The restart was not accepted. Restart the computer by hand.');

  return (
    <PageLayout
      title="Installed"
      icon="restart"
      actions={
        restarting ? undefined : (
          <button type="button" className="button button--primary" onClick={() => void restart()} disabled={busy}>
            Restart now
          </button>
        )
      }
    >
      <p className="page__intro">
        Remove the installation medium (the disc, or the virtual disc in the virtual machine's settings), then restart.
      </p>
      {restarting && (
        <p className="note" role="status">
          <StateMark kind="dashed" />
          Restarting.
        </p>
      )}
      {problem !== null && (
        <p className="note note--attention" role="alert">
          <StateMark kind="slashed" />
          {problem}
        </p>
      )}
    </PageLayout>
  );
}
