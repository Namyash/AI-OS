import { useState } from 'react';
import { StateMark } from '../../components/StateMark';
import type { ApiClient } from '../../services/api-client';
import { type Disk, type InstallState, startInstall } from '../../services/install';
import { AccountStep } from './AccountStep';
import { DiskStep } from './DiskStep';
import { FinishStep } from './FinishStep';
import './install.css';
import { PassphraseStep } from './PassphraseStep';
import { ProgressStep } from './ProgressStep';
import { ReviewStep } from './ReviewStep';
import { describeStartFailure, type Refusal } from './wording';

type Step = 'disk' | 'account' | 'passphrase' | 'review';
const STEP_ORDER: readonly Step[] = ['disk', 'account', 'passphrase', 'review'];

interface InstallWizardProps {
  client: ApiClient;
  state: InstallState;
  /** `lost` while the backend does not answer; the state shown is then the last one it gave. */
  contact: 'ok' | 'lost';
  refresh: () => Promise<void>;
}

/**
 * The installer's front end: four steps of questions while nothing is running, then progress, then the recovery key.
 * What is on screen follows the installer's own phase, so a page that is reloaded half way through lands where the
 * installation is, not at the start. The passphrase lives here, in memory, from the moment it is typed until the
 * installation has been started; it is never written anywhere by this page.
 */
export function InstallWizard({ client, state, contact, refresh }: InstallWizardProps) {
  const [step, setStep] = useState<Step>('disk');
  const [disk, setDisk] = useState<Disk | null>(null);
  const [username, setUsername] = useState('');
  const [hostname, setHostname] = useState(state.defaults.hostname);
  const [passphrase, setPassphrase] = useState('');
  const [repeat, setRepeat] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);

  const go = (target: Step) => {
    setRefusal(null);
    setStep(target);
  };
  const move = (offset: -1 | 1) => go(STEP_ORDER[Math.max(0, STEP_ORDER.indexOf(step) + offset)] ?? 'disk');

  const begin = async (typedName: string) => {
    if (disk === null) {
      return;
    }
    setSubmitting(true);
    setRefusal(null);
    try {
      await startInstall(client, {
        disk: disk.name,
        size_bytes: disk.size_bytes,
        confirm_name: typedName,
        username: username.trim(),
        hostname: hostname.trim(),
        passphrase,
      });
      setPassphrase('');
      setRepeat('');
      setStep('disk'); // if this run fails, the way forward starts at the top: the passphrase has to be typed again
      await refresh();
    } catch (error) {
      setRefusal(describeStartFailure(error));
      await refresh(); // the start may have gone through although the answer did not arrive
    } finally {
      setSubmitting(false);
    }
  };

  const startOver = () => {
    setPassphrase('');
    setRepeat('');
    setRefusal(null);
    setStep('disk');
  };

  return (
    <main className="install" aria-label="Installation">
      <div className="install__column">
        {state.phase === 'running' && <ProgressStep progress={state.progress} contactLost={contact === 'lost'} />}
        {state.phase === 'succeeded' && <FinishStep client={client} state={state} refresh={refresh} />}
        {(state.phase === 'idle' || state.phase === 'failed') && (
          <>
            {state.phase === 'failed' && step === 'disk' && <FailedNotice error={state.error} />}
            {step === 'disk' && <DiskStep client={client} chosen={disk} onChoose={setDisk} onNext={() => move(1)} />}
            {step === 'account' && (
              <AccountStep
                username={username}
                hostname={hostname}
                onUsername={setUsername}
                onHostname={setHostname}
                onBack={() => move(-1)}
                onNext={() => move(1)}
              />
            )}
            {step === 'passphrase' && (
              <PassphraseStep
                passphrase={passphrase}
                repeat={repeat}
                minLength={state.rules.min_passphrase_length}
                maxLength={state.rules.max_passphrase_length}
                onPassphrase={setPassphrase}
                onRepeat={setRepeat}
                onBack={() => move(-1)}
                onNext={() => move(1)}
              />
            )}
            {step === 'review' && disk !== null && (
              <ReviewStep
                disk={disk}
                username={username.trim()}
                hostname={hostname.trim()}
                submitting={submitting}
                refusal={refusal}
                onConfirm={(typedName) => void begin(typedName)}
                onBack={() => move(-1)}
                onChooseDisk={startOver}
              />
            )}
          </>
        )}
      </div>
    </main>
  );
}

function FailedNotice({ error }: { error: string }) {
  return (
    <div className="install-note install-note--attention install-note--block" role="alert">
      <StateMark kind="slashed" />
      <div>
        <p className="install-note__title">The last installation did not finish.</p>
        {error !== '' && <p className="install-note__detail">{error}</p>}
        <p className="install-note__detail">
          The disk may be partly written, so nothing on it can be relied on. You can try again.
        </p>
      </div>
    </div>
  );
}
