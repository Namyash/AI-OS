import { useCallback, useEffect, useRef, useState } from 'react';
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
 * installation has been started (whether the answer to the start or a later look at the installer says so); it is never
 * written anywhere by this page.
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
  /** A start this page asked for, until the installer has said what became of it. */
  const openStart = useRef<'none' | 'accepted' | 'unanswered'>('none');

  /** Back to the top with the passphrase gone: what a run that has begun, or a new choice of disk, leaves to do. */
  const startOver = useCallback(() => {
    setPassphrase('');
    setRepeat('');
    setRefusal(null);
    setSubmitting(false);
    setStep('disk');
  }, []);

  // What the installer says next settles a start. If it has run (even if it has already failed), what was typed has done
  // its work. A start whose answer never came may also not have gone through: then the page stays as it is.
  useEffect(() => {
    const begun = state.phase === 'running' || state.phase === 'succeeded';
    if (begun || openStart.current === 'accepted' || (openStart.current === 'unanswered' && state.phase === 'failed')) {
      openStart.current = 'none';
      startOver();
    }
  }, [state, startOver]);

  const go = (target: Step) => {
    setRefusal(null);
    setStep(target);
  };
  const move = (offset: -1 | 1) => go(STEP_ORDER[Math.max(0, STEP_ORDER.indexOf(step) + offset)] ?? 'disk');

  const position = { number: STEP_ORDER.indexOf(step) + 1, of: STEP_ORDER.length };

  const begin = async (typedName: string) => {
    if (disk === null) {
      return;
    }
    setSubmitting(true);
    setRefusal(null);
    openStart.current = 'none';
    try {
      await startInstall(client, {
        disk: disk.name,
        size_bytes: disk.size_bytes,
        confirm_name: typedName,
        username: username.trim(),
        hostname: hostname.trim(),
        passphrase,
      });
    } catch (error) {
      const failure = describeStartFailure(error);
      openStart.current = failure.mayHaveStarted ? 'unanswered' : 'none';
      setRefusal(failure);
      await refresh();
      setSubmitting(false);
      return;
    }
    // The page stays on this question, with nothing left to press, until the installer says where it is. Going on before
    // that would show the first question again for a moment (seconds on a slow computer), as if nothing had been started.
    openStart.current = 'accepted';
    setPassphrase('');
    setRepeat('');
    await refresh();
  };

  return (
    <main className="sheet glass" aria-label="Installation">
      {state.phase === 'running' && <ProgressStep progress={state.progress} contactLost={contact === 'lost'} />}
      {state.phase === 'succeeded' && <FinishStep client={client} state={state} refresh={refresh} />}
      {(state.phase === 'idle' || state.phase === 'failed') && (
        <>
          {step === 'disk' && (
            <DiskStep
              client={client}
              position={position}
              notice={state.phase === 'failed' && <FailedNotice error={state.error} />}
              chosen={disk}
              onChoose={setDisk}
              onNext={() => move(1)}
            />
          )}
          {step === 'account' && (
            <AccountStep
              position={position}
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
              position={position}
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
              position={position}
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
    </main>
  );
}

function FailedNotice({ error }: { error: string }) {
  return (
    <div className="note note--attention note--block well" role="alert">
      <StateMark kind="slashed" />
      <div>
        <p className="note__title">The last installation did not finish.</p>
        {error !== '' && <p className="note__detail">{error}</p>}
        <p className="note__detail">
          The disk may be partly written, so nothing on it can be relied on. You can try again.
        </p>
      </div>
    </div>
  );
}
