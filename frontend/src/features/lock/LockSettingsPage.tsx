import { type FormEvent, useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import type { ScreenLockControls } from '../../hooks/useScreenLock';
import { ApiError } from '../../services/api-error';
import './lock.css';

interface LockSettingsPageProps {
  controls: ScreenLockControls;
  onBack: () => void;
}

/** Configure the optional screen-lock PIN and auto-lock timeout. */
export function LockSettingsPage({ controls, onBack }: LockSettingsPageProps) {
  const status = controls.status;
  const enabled = status?.enabled ?? false;
  const [currentPin, setCurrentPin] = useState('');
  const [newPin, setNewPin] = useState('');
  const [repeatPin, setRepeatPin] = useState('');
  const [idleMinutes, setIdleMinutes] = useState(String(status?.idle_minutes ?? 15));
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const reportError = (caught: unknown, fallback: string) => {
    setError(caught instanceof ApiError && caught.detail ? caught.detail : fallback);
  };

  const handleSavePin = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    if (newPin !== repeatPin) {
      setError('The two new PINs do not match.');
      return;
    }
    const parsedIdle = Number.parseInt(idleMinutes, 10);
    if (!Number.isInteger(parsedIdle) || parsedIdle < 0 || parsedIdle > 120) {
      setError('Auto-lock time must be between 0 and 120 minutes.');
      return;
    }
    setBusy(true);
    try {
      await controls.setPin({
        pin: newPin,
        ...(enabled ? { current_pin: currentPin } : {}),
        idle_minutes: parsedIdle,
      });
      setCurrentPin('');
      setNewPin('');
      setRepeatPin('');
      setNotice(enabled ? 'PIN updated.' : 'Screen lock enabled.');
    } catch (caught) {
      reportError(caught, 'Could not save the PIN.');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveIdle = async () => {
    setError('');
    setNotice('');
    const parsedIdle = Number.parseInt(idleMinutes, 10);
    if (!Number.isInteger(parsedIdle) || parsedIdle < 0 || parsedIdle > 120) {
      setError('Auto-lock time must be between 0 and 120 minutes.');
      return;
    }
    setBusy(true);
    try {
      await controls.setIdle(parsedIdle);
      setNotice('Auto-lock time saved.');
    } catch (caught) {
      reportError(caught, 'Could not update the auto-lock time.');
    } finally {
      setBusy(false);
    }
  };

  const handleDisable = async () => {
    setError('');
    setNotice('');
    setBusy(true);
    try {
      await controls.disable(currentPin);
      setCurrentPin('');
      setNotice('Screen lock turned off.');
    } catch (caught) {
      reportError(caught, 'Could not turn off the screen lock.');
    } finally {
      setBusy(false);
    }
  };

  const handleLockNow = async () => {
    setError('');
    setNotice('');
    setBusy(true);
    try {
      await controls.lock();
    } catch (caught) {
      reportError(caught, 'Could not lock the screen.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageLayout
      title="Screen lock"
      icon="lock"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="lock-settings">
        <p className="lock-screen__note">
          A short PIN locks this window when you step away. Your disk passphrase stays required at start-up.
        </p>

        <form className="lock-settings__section" onSubmit={(event) => void handleSavePin(event)}>
          {enabled && (
            <label className="lock-screen__field">
              <span className="lock-screen__label">Current PIN</span>
              <input
                className="lock-screen__input"
                type="password"
                inputMode="numeric"
                autoComplete="off"
                value={currentPin}
                onChange={(event) => setCurrentPin(event.target.value)}
                disabled={busy}
              />
            </label>
          )}
          <label className="lock-screen__field">
            <span className="lock-screen__label">{enabled ? 'New PIN (4–12 digits)' : 'PIN (4–12 digits)'}</span>
            <input
              className="lock-screen__input"
              type="password"
              inputMode="numeric"
              autoComplete="off"
              value={newPin}
              onChange={(event) => setNewPin(event.target.value)}
              disabled={busy}
            />
          </label>
          <label className="lock-screen__field">
            <span className="lock-screen__label">Repeat PIN</span>
            <input
              className="lock-screen__input"
              type="password"
              inputMode="numeric"
              autoComplete="off"
              value={repeatPin}
              onChange={(event) => setRepeatPin(event.target.value)}
              disabled={busy}
            />
          </label>
          <label className="lock-screen__field">
            <span className="lock-screen__label">Auto-lock after (minutes, 0 = manual only)</span>
            <input
              className="lock-screen__input"
              type="number"
              min={0}
              max={120}
              value={idleMinutes}
              onChange={(event) => setIdleMinutes(event.target.value)}
              disabled={busy}
            />
          </label>

          {error !== '' && (
            <p className="lock-screen__error" role="alert">
              {error}
            </p>
          )}
          {notice !== '' && (
            <p className="lock-screen__ok" role="status">
              {notice}
            </p>
          )}

          <div className="lock-screen__actions">
            <button type="submit" className="button button--primary" disabled={busy}>
              {enabled ? 'Change PIN' : 'Enable screen lock'}
            </button>
            {enabled && (
              <>
                <button type="button" className="button" onClick={() => void handleSaveIdle()} disabled={busy}>
                  Save auto-lock time
                </button>
                <button type="button" className="button" onClick={() => void handleLockNow()} disabled={busy}>
                  Lock now
                </button>
                <button type="button" className="button" onClick={() => void handleDisable()} disabled={busy}>
                  Turn off screen lock
                </button>
              </>
            )}
          </div>
        </form>
      </div>
    </PageLayout>
  );
}
