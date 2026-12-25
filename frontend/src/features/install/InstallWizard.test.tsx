import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import type { InstallState } from '../../services/install';
import { jsonResponse, makeClient } from '../../test/fakes';
import {
  type FakeInstallBackend,
  fakeInstallBackend,
  RECOVERY_KEY,
  refusalResponse,
  steps,
  TARGET_DISK,
} from '../../test/install-fakes';
import { InstallWizard } from './InstallWizard';

const PASSPHRASE = 'correct horse battery staple';

/**
 * The wizard as the app runs it: the installer's state comes from the backend, and `refresh` re-reads it. `answers` counts
 * the states the wizard has shown and reacted to (the effect of a parent runs after those of its children).
 */
function Harness({
  backend,
  contact = 'ok',
  beforeAnswer,
}: {
  backend: FakeInstallBackend;
  contact?: 'ok' | 'lost';
  /** Holds back what `refresh` brings, as a slow computer does. */
  beforeAnswer?: () => Promise<void>;
}) {
  const client = useMemo(() => makeClient(backend.fetch), [backend]);
  const [state, setState] = useState<InstallState>(backend.state);
  const seen = useRef(new Set<InstallState>());
  const [answers, setAnswers] = useState(0);
  useEffect(() => {
    setAnswers(seen.current.add(state).size);
  }, [state]);
  return (
    <>
      <InstallWizard
        client={client}
        state={state}
        contact={contact}
        refresh={async () => {
          await beforeAnswer?.();
          setState({ ...backend.state }); // like every answer from the network, never the same object twice
        }}
      />
      <span data-testid="answers">{answers}</span>
    </>
  );
}

function type(label: string | RegExp, value: string): void {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function press(name: string | RegExp): void {
  fireEvent.click(screen.getByRole('button', { name }));
}

async function chooseDisk(): Promise<void> {
  fireEvent.click(await screen.findByRole('radio', { name: /Virtual disk/ }));
  press('Continue');
}

async function reachReview(): Promise<void> {
  await chooseDisk();
  type('Account name', 'owner');
  press('Continue');
  type('Passphrase', PASSPHRASE);
  type('Type it again', PASSPHRASE);
  press('Continue');
  await screen.findByRole('heading', { name: 'Check, then install' });
}

describe('the disk step', () => {
  it('offers the disks the installer accepts and shows why it will not take the others', async () => {
    render(<Harness backend={fakeInstallBackend()} />);

    const target = await screen.findByRole('radio', { name: /Virtual disk/ });
    const medium = screen.getByRole('radio', { name: /Install medium/ });
    expect(target).toBeEnabled();
    expect(medium).toBeDisabled();
    expect(medium).toHaveAccessibleDescription(/This is the disk the system started from\./);
    expect(medium).toHaveAccessibleDescription(/backs the live medium/);
    expect(screen.getByText(/sda, 64\.0 GiB/)).toBeInTheDocument();
  });

  it('cannot go on until a disk is chosen', async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await screen.findByRole('radio', { name: /Virtual disk/ });

    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: /Virtual disk/ }));
    expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled();
  });

  it('keeps the choice when the list is read again and the disk is still there, and drops it when it is not', async () => {
    const backend = fakeInstallBackend();
    render(<Harness backend={backend} />);
    fireEvent.click(await screen.findByRole('radio', { name: /Virtual disk/ }));

    press('Look again');
    expect(screen.getByRole('button', { name: 'Continue' }), 'while the list is being read').toBeDisabled();
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeChecked();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled();

    backend.disks = [{ ...TARGET_DISK, eligible: false, reason: 'mounted', detail: '/dev/sda is mounted' }];
    press('Look again');
    expect(await screen.findByText(/This disk is in use/)).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: /Virtual disk/ })).not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();

    backend.disks = [];
    press('Look again');
    expect(await screen.findByText('No disk was found.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();
  });

  it('says so when no disk is found or the list cannot be read, and can look again', async () => {
    const backend = fakeInstallBackend({}, []);
    render(<Harness backend={backend} />);
    expect(await screen.findByText('No disk was found.')).toBeInTheDocument();

    backend.disks = [TARGET_DISK];
    press('Look again');
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeInTheDocument();
  });

  it('reports a list that could not be read', async () => {
    const backend = fakeInstallBackend();
    const original = backend.fetch;
    backend.fetch = (input, init) =>
      input.endsWith('/v1/install/disks') ? Promise.reject(new TypeError('Failed to fetch')) : original(input, init);
    render(<Harness backend={backend} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('The disks could not be listed.');
  });

  it('moves focus to the heading of each step, as a page change is announced', async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await screen.findByRole('radio', { name: /Virtual disk/ });
    expect(screen.getByRole('heading', { name: 'Choose the disk to install on' })).toHaveFocus();

    fireEvent.click(screen.getByRole('radio', { name: /Virtual disk/ }));
    press('Continue');

    expect(screen.getByRole('heading', { name: 'Name the account and the computer' })).toHaveFocus();
  });
});

describe('where one is', () => {
  const position = () => screen.queryByText(/^Step \d of \d$/)?.textContent;

  it('is said on each of the questions, and on no page after them', async () => {
    const backend = fakeInstallBackend();
    render(<Harness backend={backend} />);

    expect(position()).toBe('Step 1 of 4');
    await chooseDisk();
    expect(position()).toBe('Step 2 of 4');
    type('Account name', 'owner');
    press('Continue');
    expect(position()).toBe('Step 3 of 4');
    press('Back');
    expect(position()).toBe('Step 2 of 4');
  });

  it.each([
    ['while it installs', { phase: 'running' }],
    ['at the recovery key', { phase: 'succeeded', recovery_key: 'pending' }],
    ['at the restart', { phase: 'succeeded', recovery_key: 'acknowledged' }],
  ] as const)('has no number %s', (_when, state) => {
    render(<Harness backend={fakeInstallBackend(state)} />);

    expect(screen.getByRole('heading', { level: 2 })).toBeInTheDocument();
    expect(position()).toBeUndefined();
  });
});

describe('a disk that reports no model', () => {
  const unnamed = { ...TARGET_DISK, model: '' };

  it('is called "Disk" on the list and named once on the review page, not twice', async () => {
    render(<Harness backend={fakeInstallBackend({}, [unnamed])} />);

    fireEvent.click(await screen.findByRole('radio', { name: /Disk\s+sda, 64\.0 GiB/ }));
    press('Continue');
    type('Account name', 'owner');
    press('Continue');
    type('Passphrase', PASSPHRASE);
    type('Type it again', PASSPHRASE);
    press('Continue');

    const summary = await screen.findByText('Disk, sda, 64.0 GiB');
    expect(summary).toBeInTheDocument();
    expect(document.body.textContent).not.toContain('sdasda');
  });
});

describe('the account and passphrase steps', () => {
  it("starts the computer name from the installer's default and needs an account name", async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await chooseDisk();

    expect(screen.getByLabelText('Computer name')).toHaveValue('pai');
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();
    type('Account name', 'owner');
    expect(screen.getByRole('button', { name: 'Continue' })).toBeEnabled();
  });

  it("holds the passphrase to the installer's own length limits and to being typed twice", async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await chooseDisk();
    type('Account name', 'owner');
    press('Continue');
    const next = screen.getByRole('button', { name: 'Continue' });

    expect(screen.getByRole('status')).toHaveTextContent('At least 12 characters.');
    type('Passphrase', 'short');
    type('Type it again', 'short');
    expect(screen.getByRole('status')).toHaveTextContent('Use at least 12 characters (5 so far).');
    expect(next).toBeDisabled();

    type('Passphrase', PASSPHRASE);
    expect(screen.getByRole('status')).toHaveTextContent('The two entries are not the same.');
    expect(next).toBeDisabled();

    type('Type it again', PASSPHRASE);
    expect(screen.getByRole('status')).toHaveTextContent('The two entries match.');
    expect(next).toBeEnabled();
  });

  it('keeps the passphrase out of the page text and in password fields', async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await chooseDisk();
    type('Account name', 'owner');
    press('Continue');
    type('Passphrase', PASSPHRASE);

    expect(screen.getByLabelText('Passphrase')).toHaveAttribute('type', 'password');
    expect(document.body.textContent).not.toContain(PASSPHRASE);
  });

  it('goes back without losing what was typed', async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await chooseDisk();
    type('Account name', 'owner');
    press('Continue');
    press('Back');

    expect(screen.getByLabelText('Account name')).toHaveValue('owner');
  });
});

describe('the review step and starting', () => {
  it("keeps the destructive button off until the disk's own name is typed", async () => {
    render(<Harness backend={fakeInstallBackend()} />);
    await reachReview();
    const erase = screen.getByRole('button', { name: 'Erase the disk and install' });

    expect(screen.getByText(/Everything on sda will be erased/)).toBeInTheDocument();
    expect(erase).toBeDisabled();
    type(/Type sda to confirm/, 'sdb');
    expect(erase).toBeDisabled();
    type(/Type sda to confirm/, 'sda');
    expect(erase).toBeEnabled();
  });

  it('sends exactly the chosen disk, the size it was shown, the confirmation, the names and the passphrase', async () => {
    const backend = fakeInstallBackend();
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');

    press('Erase the disk and install');

    expect(await screen.findByRole('heading', { name: 'Installing' })).toBeInTheDocument();
    expect(backend.calls.filter((call) => call.method === 'POST')).toEqual([
      {
        method: 'POST',
        path: '/v1/install',
        body: {
          disk: 'sda',
          size_bytes: TARGET_DISK.size_bytes,
          confirm_name: 'sda',
          username: 'owner',
          hostname: 'pai',
          passphrase: PASSPHRASE,
        },
      },
    ]);
  });

  it('stays on the last question, with nothing to press, until the installer says that it has begun', async () => {
    const backend = fakeInstallBackend();
    let answer = () => {};
    const beforeAnswer = vi.fn(() => new Promise<void>((resolve) => (answer = resolve)));
    render(<Harness backend={backend} beforeAnswer={beforeAnswer} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');
    await waitFor(() => expect(beforeAnswer).toHaveBeenCalled());

    expect(screen.getByRole('heading', { name: 'Check, then install' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Starting' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Back' })).toBeDisabled();
    answer();
    expect(await screen.findByRole('heading', { name: 'Installing' })).toBeInTheDocument();
    expect(backend.calls.filter(({ path }) => path === '/v1/install/disks')).toHaveLength(1);
  });

  it('goes back to the first question when the installer knows nothing of the start it accepted', async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => jsonResponse(backend.state, 202); // and it is still idle: its service was started anew
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');

    expect(await screen.findByRole('heading', { name: 'Choose the disk to install on' })).toBeInTheDocument();
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeEnabled();
    press('Continue');
    press('Continue');
    expect(screen.getByLabelText('Passphrase')).toHaveValue('');
  });

  it('drops the passphrase from the page as soon as the installation has started', async () => {
    const backend = fakeInstallBackend();
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');
    await screen.findByRole('heading', { name: 'Installing' });

    expect(screen.queryAllByDisplayValue(PASSPHRASE)).toHaveLength(0);
    expect(document.body.textContent).not.toContain(PASSPHRASE);
  });

  it("shows the installer's sentence when it refuses the disk, and offers to choose again", async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => refusalResponse('size-changed', 'sda is not the size that was shown');
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');

    press('Erase the disk and install');

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The disk is not the size that was shown. Choose it again.',
    );
    press('Choose the disk again');
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeInTheDocument();
  });

  it('can choose the same disk again after its size changed: the only disk must not be a dead end', async () => {
    const backend = fakeInstallBackend();
    render(<Harness backend={backend} />);
    await reachReview();
    // The disk was swapped for a bigger one of the same name; the installer refuses the size the page was shown.
    backend.disks = [{ ...TARGET_DISK, size_bytes: 2 * TARGET_DISK.size_bytes }];
    backend.onStart = () => refusalResponse('size-changed', 'sda is not the size that was shown');
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');
    await screen.findByRole('alert');
    press('Choose the disk again');

    const bigger = await screen.findByRole('radio', { name: /sda, 128\.0 GiB/ });
    expect(bigger, 'a choice made from the old list is not a choice of this disk').not.toBeChecked();
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();
    fireEvent.click(bigger);
    press('Continue');
    press('Continue');
    type('Passphrase', PASSPHRASE);
    type('Type it again', PASSPHRASE);
    press('Continue');
    backend.onStart = undefined;
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');

    expect(await screen.findByRole('heading', { name: 'Installing' })).toBeInTheDocument();
    expect(backend.calls.filter((call) => call.path === '/v1/install').at(-1)?.body).toMatchObject({
      size_bytes: 2 * TARGET_DISK.size_bytes,
    });
  });

  it("shows what was wrong with the typed details, without the installer's plumbing prefix", async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () =>
      refusalResponse('invalid-input', 'invalid plan: username must start with a lowercase letter');
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');

    press('Erase the disk and install');

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('The details were not accepted. username must start with a lowercase letter');
    expect(alert).not.toHaveTextContent('invalid plan');
    expect(screen.queryByRole('button', { name: 'Choose the disk again' })).not.toBeInTheDocument();
  });

  it('says so, and re-reads the installer, when the answer to the start never came', async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => {
      throw new TypeError('Failed to fetch');
    };
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');

    press('Erase the disk and install');

    expect(await screen.findByRole('alert')).toHaveTextContent('The installer service did not answer');
    expect(screen.getByRole('heading', { name: 'Check, then install' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Erase the disk and install' })).toBeEnabled(); // it can be tried again
  });

  describe('when the answer to the start is lost although the installation began', () => {
    /** The installer takes the request and moves on to `phase`; the page never hears back. */
    async function startAndLoseTheAnswer(backend: FakeInstallBackend, after: Partial<InstallState>): Promise<void> {
      backend.onStart = () => {
        backend.state = { ...backend.state, ...after };
        throw new TypeError('Failed to fetch');
      };
      render(<Harness backend={backend} />);
      await reachReview();
      type(/Type sda to confirm/, 'sda');
      press('Erase the disk and install');
    }

    it('shows the progress and drops the passphrase', async () => {
      const backend = fakeInstallBackend();
      await startAndLoseTheAnswer(backend, { phase: 'running' });

      expect(await screen.findByRole('heading', { name: 'Installing' })).toBeInTheDocument();
      expect(screen.queryByText(/did not answer/)).not.toBeInTheDocument();
    });

    it('says so when that installation has already failed, instead of leaving the review page standing', async () => {
      const backend = fakeInstallBackend();
      await startAndLoseTheAnswer(backend, { phase: 'failed', error: 'step mkfs failed: mkfs.ext4 failed (exit 1)' });

      expect(await screen.findByText('The last installation did not finish.')).toBeInTheDocument();
      expect(screen.getByText(/step mkfs failed/)).toBeInTheDocument();
      expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeChecked();
      press('Continue');
      press('Continue');
      expect(screen.getByLabelText('Passphrase')).toHaveValue('');
      expect(screen.getByLabelText('Type it again')).toHaveValue('');
    });

    it('goes on to the recovery key when that installation has already finished', async () => {
      const backend = fakeInstallBackend();
      await startAndLoseTheAnswer(backend, { phase: 'succeeded', recovery_key: 'pending' });

      expect(await screen.findByRole('heading', { name: 'Installed. Keep the recovery key.' })).toBeInTheDocument();
    });
  });

  it('keeps a refused start on the review page when an earlier installation had failed', async () => {
    const backend = fakeInstallBackend({ phase: 'failed', error: 'step wipe failed' });
    backend.onStart = () => refusalResponse('mounted', '/dev/sda is mounted at /mnt');
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');

    // Not at once: only the installer's next answer could send the page back to the start.
    await waitFor(() => expect(screen.getByTestId('answers')).toHaveTextContent('2'));
    expect(screen.getByRole('alert')).toHaveTextContent('This disk is in use.');
    expect(screen.getByRole('heading', { name: 'Check, then install' })).toBeInTheDocument();
  });
});

describe('starting again after a failure', () => {
  it('begins at the top with the passphrase gone, so it has to be typed again', async () => {
    const backend = fakeInstallBackend();
    backend.onStart = () => {
      backend.state = { ...backend.state, phase: 'failed', error: 'step mkfs failed: mkfs.ext4 failed (exit 1)' };
      return jsonResponse(backend.state, 202);
    };
    render(<Harness backend={backend} />);
    await reachReview();
    type(/Type sda to confirm/, 'sda');
    press('Erase the disk and install');

    expect(await screen.findByText('The last installation did not finish.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Choose the disk to install on' })).toBeInTheDocument();
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeChecked();
    press('Continue'); // the disk and the account name are remembered
    expect(screen.getByLabelText('Account name')).toHaveValue('owner');
    press('Continue');

    expect(screen.getByLabelText('Passphrase')).toHaveValue('');
    expect(screen.getByLabelText('Type it again')).toHaveValue('');
    expect(screen.getByRole('button', { name: 'Continue' })).toBeDisabled();
  });
});

describe('progress and failure', () => {
  it('shows the steps the installer reported, in words, and where it is', () => {
    const backend = fakeInstallBackend({
      phase: 'running',
      progress: steps(
        ['wipe', 'done'],
        ['partition', 'done'],
        ['luks-format', 'running'],
        ['mkfs', 'pending'],
        ['made-up-step', 'pending'],
      ),
    });
    render(<Harness backend={backend} />);

    expect(screen.getByRole('progressbar', { name: 'Installation progress' })).toHaveAttribute('value', '2');
    expect(screen.getByRole('progressbar')).toHaveAttribute('max', '5');
    expect(screen.getByText('Setting up encryption (step 3 of 5)')).toBeInTheDocument();
    const list = within(screen.getByRole('list'));
    expect(list.getByText(/Clearing the disk/)).toBeInTheDocument();
    expect(list.getByText(/Made up step/)).toBeInTheDocument(); // an unknown step still reads as words
    expect(screen.getByText(/Do not turn the computer off/)).toBeInTheDocument();
  });

  it('does not count a rollback among the steps', () => {
    const backend = fakeInstallBackend({
      phase: 'running',
      progress: steps(['wipe', 'failed'], ['mkfs', 'pending'], ['rollback', 'running']),
    });
    render(<Harness backend={backend} />);

    expect(screen.getByRole('progressbar')).toHaveAttribute('max', '2');
  });

  it('says it is starting before the installer has announced its steps', () => {
    render(<Harness backend={fakeInstallBackend({ phase: 'running' })} />);

    expect(screen.getByText('Starting.')).toBeInTheDocument();
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  });

  it('says when contact with the installer service is lost, and that the installation goes on', () => {
    render(<Harness backend={fakeInstallBackend({ phase: 'running' })} contact="lost" />);

    expect(screen.getByRole('alert')).toHaveTextContent('The installation keeps going');
  });

  it('after a failure, says what went wrong and that the disk may be partly written, and starts again', async () => {
    const backend = fakeInstallBackend({
      phase: 'failed',
      error: 'step mkfs failed: mkfs.ext4 failed (exit 1)',
      progress: steps(['mkfs', 'failed']),
    });
    render(<Harness backend={backend} />);

    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent('The last installation did not finish.');
    expect(notice).toHaveTextContent('step mkfs failed');
    expect(notice).toHaveTextContent('may be partly written');
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeInTheDocument();
  });
});

describe('the recovery key and the restart', () => {
  const finished = () => fakeInstallBackend({ phase: 'succeeded', recovery_key: 'pending' });

  it('does not show the key until it is asked for', () => {
    render(<Harness backend={finished()} />);

    expect(screen.getByRole('heading', { name: 'Installed. Keep the recovery key.' })).toBeInTheDocument();
    expect(screen.queryByText(RECOVERY_KEY)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Restart now' })).not.toBeInTheDocument();
  });

  it('shows the key on request and lets the user go on only after saying they have kept it', async () => {
    render(<Harness backend={finished()} />);
    screen.getByRole('button', { name: 'Show the recovery key' }).focus();
    press('Show the recovery key');

    const key = await screen.findByRole('group', { name: 'Recovery key' });
    expect(key).toHaveTextContent(RECOVERY_KEY);
    await waitFor(() => expect(key).toHaveFocus()); // it replaced the button that had it
    const next = screen.getByRole('button', { name: 'Continue' });
    expect(next).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/I have written the recovery key down/));
    expect(next).toBeEnabled();
  });

  it('forgets the key the moment it is confirmed, and only then offers the restart', async () => {
    const backend = finished();
    render(<Harness backend={backend} />);
    press('Show the recovery key');
    await screen.findByText(RECOVERY_KEY);
    fireEvent.click(screen.getByLabelText(/I have written the recovery key down/));

    screen.getByRole('button', { name: 'Continue' }).focus(); // a real click or key press does this by itself
    press('Continue');

    const heading = await screen.findByRole('heading', { name: 'Installed' });
    await waitFor(() => expect(heading).toHaveFocus()); // the button that had it is gone
    expect(screen.queryByText(RECOVERY_KEY)).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain(RECOVERY_KEY);
    expect(backend.calls.map((call) => call.path)).toContain('/v1/install/acknowledge');

    press('Restart now');
    expect(await screen.findByText('Restarting.')).toBeInTheDocument();
    expect(backend.calls.at(-1)).toEqual({ method: 'POST', path: '/v1/install/reboot', body: undefined });
  });

  it('tells the user when the key could not be shown and lets them try again', async () => {
    const backend = finished();
    const original = backend.fetch;
    let failures = 1;
    backend.fetch = (input, init) => {
      if (input.endsWith('/recovery-key') && failures-- > 0) {
        return Promise.reject(new TypeError('Failed to fetch'));
      }
      return original(input, init);
    };
    render(<Harness backend={backend} />);

    press('Show the recovery key');
    expect(await screen.findByRole('alert')).toHaveTextContent('The recovery key could not be shown. Try again.');
    press('Show the recovery key');

    expect(await screen.findByText(RECOVERY_KEY)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('tells the user to restart by hand when the restart is not accepted', async () => {
    const backend = fakeInstallBackend({ phase: 'succeeded', recovery_key: 'acknowledged' });
    const original = backend.fetch;
    backend.fetch = (input, init) =>
      input.endsWith('/reboot') ? Promise.reject(new TypeError('Failed to fetch')) : original(input, init);
    render(<Harness backend={backend} />);

    press('Restart now');

    expect(await screen.findByRole('alert')).toHaveTextContent('Restart the computer by hand.');
  });
});
