import type { ApiClient } from '../../services/api-client';
import type { InstallState } from '../../services/install';
import { RecoveryKeyStep } from './RecoveryKeyStep';
import { RestartStep } from './RestartStep';

interface FinishStepProps {
  client: ApiClient;
  state: InstallState;
  refresh: () => Promise<void>;
}

/** After a successful installation: the recovery key first, and the restart only once the key is confirmed. */
export function FinishStep({ client, state, refresh }: FinishStepProps) {
  return state.recovery_key === 'pending' ? (
    <RecoveryKeyStep client={client} refresh={refresh} />
  ) : (
    <RestartStep client={client} />
  );
}
