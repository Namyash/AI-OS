import { type FormEvent, useEffect, useRef, useState } from 'react';
import type { ScreenLockControls } from '../../hooks/useScreenLock';
import { ApiError } from '../../services/api-error';
import './lock.css';

interface LockScreenProps {
  controls: ScreenLockControls;
}

/**
 * Shown instead of the entire workspace when the screen is locked.
 * Conversations, models and earlier chats are unmounted while this is displayed.
 */
export function LockScreen({ controls }: LockScreenProps) {
  const [pin, setPin] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    inputRef.current?.focus({ preventScroll: true });
  }, []);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (pin.length === 0 || busy) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await controls.unlock(pin);
      setPin('');
    } catch (caught) {
      setPin('');
      if (caught instanceof ApiError && caught.detail) {
        setError(caught.detail);
      } else {
        setError('Could not unlock the screen.');
      }
      inputRef.current?.focus({ preventScroll: true });
    } finally {
      setBusy(false);
    }
  };

  const retrySeconds = controls.status?.retry_after_seconds ?? 0;

  return (
    <main className="lock-screen" aria-label="Screen locked">
      <div className="lock-screen__card glass">
        <h2 className="lock-screen__title">Screen locked</h2>
        <p className="lock-screen__note">Type your PIN to continue.</p>
        <form className="lock-screen__form" onSubmit={(event) => void handleSubmit(event)}>
          <label className="lock-screen__field">
            <span className="lock-screen__label">PIN</span>
            <input
              ref={inputRef}
              className="lock-screen__input"
              type="password"
              inputMode="numeric"
              autoComplete="off"
              value={pin}
              onChange={(event) => setPin(event.target.value)}
              disabled={busy}
            />
          </label>
          {(error !== '' || retrySeconds > 0) && (
            <p className="lock-screen__error" role="alert">
              {error !== '' ? error : `Too many wrong PINs. Wait ${retrySeconds} seconds.`}
            </p>
          )}
          <div className="lock-screen__actions">
            <button type="submit" className="button button--primary" disabled={busy || pin.length === 0}>
              {busy ? 'Checking...' : 'Unlock'}
            </button>
          </div>
        </form>
      </div>
    </main>
  );
}
