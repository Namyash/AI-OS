import { useId } from 'react';
import type { ApiClient } from '../../services/api-client';
import type { InstallState } from '../../services/install';
import { RecoveryKeyPanel } from './RecoveryKeyPanel';
import { RestartPanel } from './RestartPanel';
import { StepHeading } from './StepHeading';

interface FinishStepProps {
  client: ApiClient;
  state: InstallState;
  refresh: () => Promise<void>;
}

/** After a successful installation: the recovery key first, and the restart only once the key is confirmed. */
export function FinishStep({ client, state, refresh }: FinishStepProps) {
  const headingId = useId();
  const keyIsPending = state.recovery_key === 'pending';

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>{keyIsPending ? 'Installed. Keep the recovery key.' : 'Installed'}</StepHeading>
      {keyIsPending ? <RecoveryKeyPanel client={client} refresh={refresh} /> : <RestartPanel client={client} />}
    </section>
  );
}
