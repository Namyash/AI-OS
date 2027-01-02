import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from './App';
import type { FetchLike } from './services/api-client';
import type { Assistant } from './services/assistant';
import { FAILED, LOADING, NONE, READY, UNAVAILABLE } from './test/assistant-fakes';
import { fakeBackend } from './test/conversation-fakes';
import { hangingFetch, jsonResponse, makeClient, unauthorizedResponse } from './test/fakes';
import { fakeInstallBackend } from './test/install-fakes';
import { fakeModelStore, model } from './test/models-fakes';

function renderApp(fetch: FetchLike) {
  return render(<App client={makeClient(fetch)} />);
}

/** The page of an installed system without a model, or with one, once it knows that it is one. */
async function renderInstalledSystem(assistant: Assistant = NONE): Promise<HTMLElement> {
  renderApp(fakeBackend({ assistant }).fetch);
  return screen.findByRole('main', { name: 'Conversation' });
}

describe('App shell: truthful state', () => {
  it('shows the backend as connected, with its version, once /health answers', async () => {
    renderApp(fakeBackend().fetch);

    expect(await screen.findByText('Backend connected')).toBeInTheDocument();
    expect(screen.getByText('Version 0.0.1')).toBeInTheDocument();
  });

  it('shows the backend as connecting while the first answer is pending', () => {
    renderApp(hangingFetch);

    expect(screen.getByText('Backend connecting')).toBeInTheDocument();
  });

  it('shows the backend as unreachable, and says it is retrying, when the request fails', async () => {
    renderApp(() => Promise.reject(new TypeError('Failed to fetch')));

    expect(await screen.findByText('Backend unreachable')).toBeInTheDocument();
    expect(screen.getByText('Connection failed. Retrying.')).toBeInTheDocument();
  });

  it('says this window has no valid session, and how to get one, when the backend answers 401', async () => {
    const fetch = vi.fn<FetchLike>(async () => unauthorizedResponse());

    renderApp(fetch);

    expect(await screen.findByText('No valid session')).toBeInTheDocument();
    expect(
      screen.getByText(
        'This window has no valid session with the assistant service. Restarting the session restores it.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText('Backend connected')).not.toBeInTheDocument();
    // A 401 is not hammered: every question is asked once; the next ones come much later.
    const asked = fetch.mock.calls.map(([url]) => new URL(url).pathname);
    expect(asked.sort()).toEqual(['/health', '/v1/assistant', '/v1/install/state', '/v1/lock']);
  });

  it('labels the network state as reported by the browser and follows it', async () => {
    renderApp(fakeBackend().fetch);
    expect(screen.getByText('Browser reports online')).toBeInTheDocument();

    act(() => {
      vi.spyOn(window.navigator, 'onLine', 'get').mockReturnValue(false);
      window.dispatchEvent(new Event('offline'));
    });

    expect(screen.getByText('Browser reports offline')).toBeInTheDocument();
    await screen.findByText('Backend connected'); // let the pending health check settle inside act
  });

  it.each<[Assistant, string]>([
    [NONE, 'No model loaded'],
    [LOADING, 'Loading Toy model'],
    [READY, 'Toy model'],
    [FAILED, 'Model failed There was not enough memory for it.'],
    [UNAVAILABLE, 'No model loaded The engine does not answer.'],
  ])('says in the header how the model is, with the reason where there is one: %j', async (assistant, words) => {
    renderApp(fakeBackend({ assistant }).fetch);
    const header = within(screen.getByRole('banner'));
    expect(header.getByRole('heading', { level: 1, name: 'Private AI OS' })).toBeInTheDocument();
    const state = header.getByRole('status');
    expect(state).toHaveTextContent('Looking for the model');

    await screen.findByRole('main', { name: 'Conversation' });
    // The same live region, so a screen reader hears of the change.
    expect(header.getByRole('status')).toBe(state);
    expect(state.textContent?.trim()).toBe(words);
  });
});

describe('App shell: before the backend has said what this system is', () => {
  it('claims neither: not that a model is missing, and not that there is something to install', async () => {
    const backend = fakeInstallBackend();
    let answer = () => {};
    const slow: FetchLike = async (url, init) => {
      if (new URL(url).pathname === '/v1/install/state') {
        await new Promise<void>((resolve) => {
          answer = resolve;
        });
      }
      return backend.fetch(url, init);
    };
    renderApp(slow);

    expect(await screen.findByText('Backend connected')).toBeInTheDocument();
    const main = screen.getByRole('main', { name: 'Starting' });
    expect(main).toHaveTextContent('Starting. On a slow computer this takes a moment.');
    expect(document.body.textContent).not.toMatch(/choose a model|install/i);

    answer();
    expect(await screen.findByRole('main', { name: 'Installation' })).toBeInTheDocument();
    expect(main).not.toBeInTheDocument();
  });

  it('goes on asking when the installer does not answer the first time', async () => {
    const backend = fakeInstallBackend();
    let failures = 1;
    renderApp((url, init) =>
      new URL(url).pathname === '/v1/install/state' && failures-- > 0
        ? Promise.reject(new TypeError('Failed to fetch'))
        : backend.fetch(url, init),
    );

    expect(screen.getByRole('main', { name: 'Starting' })).toBeInTheDocument();
    expect(await screen.findByRole('main', { name: 'Installation' })).toBeInTheDocument();
  });
});

describe('App shell: before the backend has said which model is loaded', () => {
  it('does not claim that there is none', async () => {
    const backend = fakeBackend();
    let answer = () => {};
    backend.answers['GET /v1/assistant'] = async () => {
      await new Promise<void>((resolve) => {
        answer = resolve;
      });
      return jsonResponse(READY);
    };
    renderApp(backend.fetch);

    expect(await screen.findByText('Backend connected')).toBeInTheDocument();
    expect(screen.getByRole('main', { name: 'Starting' })).toBeInTheDocument();
    answer();
    expect(await screen.findByRole('heading', { level: 2, name: 'Talk to Toy model' })).toBeInTheDocument();
  });

  it('does not wait for it without end', async () => {
    const backend = fakeBackend();
    backend.answers['GET /v1/assistant'] = () => Promise.reject(new TypeError('Failed to fetch'));
    renderApp(backend.fetch);
    expect(await screen.findByRole('heading', { level: 2, name: 'Choose a model to begin' })).toBeInTheDocument();
  });
});

describe('App shell: the install wizard', () => {
  it('shows the wizard instead of the conversation when the backend says this is an installable live session', async () => {
    const backend = fakeInstallBackend();

    renderApp(backend.fetch);

    expect(await screen.findByRole('main', { name: 'Installation' })).toBeInTheDocument();
    expect(screen.queryByRole('main', { name: 'Conversation' })).not.toBeInTheDocument();
    expect(await screen.findByRole('radio', { name: /Virtual disk/ })).toBeInTheDocument();
  });

  it('keeps the header and the status bar the boot self-check looks for, so the kiosk still reports itself up', async () => {
    renderApp(fakeInstallBackend().fetch);
    await screen.findByRole('main', { name: 'Installation' });

    const shell = document.querySelector('#root .app-shell, .app-shell');
    expect(shell).not.toBeNull();
    expect(within(shell as HTMLElement).getByRole('banner')).toBeInTheDocument();
    expect(await within(shell as HTMLElement).findByText('Backend connected')).toBeInTheDocument();
    expect(shell?.querySelector('section[aria-label="System status"] [role="status"]')).not.toBeNull();
  });

  it('shows the conversation on a system that cannot be installed from', async () => {
    const backend = fakeInstallBackend();
    backend.unavailable = true;

    renderApp(backend.fetch);

    expect(await screen.findByRole('main', { name: 'Conversation' })).toBeInTheDocument();
    await waitFor(() => expect(backend.calls.some((call) => call.path === '/v1/install/state')).toBe(true));
    expect(screen.queryByRole('main', { name: 'Installation' })).not.toBeInTheDocument();
  });
});

describe('App shell: conversation and composer', () => {
  it.each([NONE, READY])(
    'promises no guarantee that no test exercises yet, when the assistant is $state',
    async (assistant) => {
      await renderInstalledSystem(assistant);

      // Approvals, memory and encryption are not built, and what runs where is not shown. Wording like this may appear once
      // the feature exists and a test exercises it (THREAT_MODEL section 3, PHASE1_PLAN definition of done), not before.
      const unbuiltGuarantees = /approv|cloud|stored|encrypt|locally|\bsecure|\bsafe\b|\bprivate data/i;
      const visibleText = document.body.textContent ?? '';

      expect(visibleText).not.toMatch(unbuiltGuarantees);
      expect(visibleText).toMatch(/Choose a model to begin|Talk to Toy model/); // the page was rendered and read
    },
  );

  it('disables the message box and the send button and shows why', async () => {
    await renderInstalledSystem();

    const box = screen.getByRole('textbox', { name: 'Message' });
    expect(box).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    expect(screen.getByText('Messaging is off until a model is loaded.')).toBeVisible();
    expect(box).toHaveAccessibleDescription('Messaging is off until a model is loaded.');
  });

  it('cannot be focused, so nothing can be typed or sent, while disabled', async () => {
    await renderInstalledSystem();
    const box = screen.getByRole('textbox', { name: 'Message' });
    const send = screen.getByRole('button', { name: 'Send' });

    // A disabled control refuses focus and so never receives keystrokes. Styling that only looks disabled, or
    // aria-disabled alone, would take focus here and fail.
    box.focus();
    expect(box).not.toHaveFocus();
    send.focus();
    expect(send).not.toHaveFocus();
    expect(box).toHaveValue('');
  });

  it('offers nothing for features that do not exist: no navigation, links, settings or extra controls', async () => {
    await renderInstalledSystem();

    expect(screen.queryByRole('navigation')).not.toBeInTheDocument();
    expect(screen.queryAllByRole('link')).toHaveLength(0);
    const buttons = screen.getAllByRole('button').map((button) => button.textContent);
    expect(buttons).toEqual([
      'Models',
      'Send',
      'Earlier conversations',
      'Tasks',
      'Memory',
      'Security',
      'Files',
      'Settings',
      'Screen lock',
    ]);
    expect(screen.getAllByRole('textbox')).toHaveLength(1);
  });

  it('has one landmark for each part of the shell, and a named status region', async () => {
    await renderInstalledSystem();

    expect(screen.getByRole('banner')).toBeInTheDocument();
    expect(screen.getByRole('main')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'System status' })).toBeInTheDocument();
  });
});

describe('App shell: the page of the models', () => {
  it('is opened from the conversation, and leads back to where the first Tab reaches it again', async () => {
    const store = fakeModelStore({ models: [model()] });
    store.answers['GET /v1/assistant'] = () => jsonResponse(NONE);
    renderApp(store.fetch);
    fireEvent.click(await screen.findByRole('button', { name: 'Models' }));

    expect(screen.getByRole('main', { name: 'Models' })).toBeInTheDocument();
    expect(screen.queryByRole('main', { name: 'Conversation' })).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Delete Llama 3.2 3B' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('main', { name: 'Conversation' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Choose a model to begin' })).toHaveFocus();
  });

  it('loads a model, which the header and the conversation follow, until one can write', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore({ models: [model()] });
    let assistant = NONE;
    store.answers['GET /v1/assistant'] = () => jsonResponse(assistant);
    store.answers['POST /v1/assistant'] = () => {
      assistant = { ...LOADING, model: { file: 'llama.gguf', name: 'Llama 3.2 3B' } };
      return jsonResponse(assistant, 202);
    };
    renderApp(store.fetch);
    const header = within(screen.getByRole('banner'));
    fireEvent.click(await screen.findByRole('button', { name: 'Models' }));
    fireEvent.click(await screen.findByRole('button', { name: /^Use Llama 3\.2 3B/ }));
    expect(await header.findByText('Loading Llama 3.2 3B')).toBeInTheDocument();
    expect(store.bodies).toEqual([{ file: 'llama.gguf' }]);

    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('heading', { level: 2, name: 'Loading Llama 3.2 3B' })).toHaveFocus();
    assistant = { ...assistant, state: 'ready' };
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(header.getByText('Llama 3.2 3B')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
    vi.useRealTimers();
  });
});
