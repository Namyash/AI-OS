import { act, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from './App';
import type { FetchLike } from './services/api-client';
import { HEALTH_BODY, hangingFetch, jsonResponse, makeClient, unauthorizedResponse } from './test/fakes';
import { fakeInstallBackend } from './test/install-fakes';

function renderApp(fetch: FetchLike) {
  return render(<App client={makeClient(fetch)} />);
}

/** An installed system whose backend is up: there is no installer to ask. */
const healthy: FetchLike = async (url) =>
  jsonResponse(new URL(url).pathname === '/v1/install/state' ? { available: false } : HEALTH_BODY);

/** The page of an installed system, once it knows that it is one. */
async function renderInstalledSystem(): Promise<HTMLElement> {
  renderApp(healthy);
  return screen.findByRole('main', { name: 'Conversation' });
}

describe('App shell: truthful state', () => {
  it('shows the backend as connected, with its version, once /health answers', async () => {
    renderApp(healthy);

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
    // A 401 is not hammered: one health check and one question to the installer; the next ones come much later.
    const asked = fetch.mock.calls.map(([url]) => new URL(url).pathname);
    expect(asked.filter((path) => path === '/health')).toHaveLength(1);
    expect(asked.filter((path) => path === '/v1/install/state')).toHaveLength(1);
    expect(asked).toHaveLength(2);
  });

  it('labels the network state as reported by the browser and follows it', async () => {
    renderApp(healthy);
    expect(screen.getByText('Browser reports online')).toBeInTheDocument();

    act(() => {
      vi.spyOn(window.navigator, 'onLine', 'get').mockReturnValue(false);
      window.dispatchEvent(new Event('offline'));
    });

    expect(screen.getByText('Browser reports offline')).toBeInTheDocument();
    await screen.findByText('Backend connected'); // let the pending health check settle inside act
  });

  it('says "No model loaded" in the header, with the reason', () => {
    renderApp(healthy);

    const header = within(screen.getByRole('banner'));
    expect(header.getByRole('heading', { level: 1, name: 'Private AI OS' })).toBeInTheDocument();
    expect(header.getByText('No model loaded')).toBeInTheDocument();
    expect(header.getByText('Model support is not part of this build yet.')).toBeInTheDocument();
  });
});

describe('App shell: before the backend has said what this system is', () => {
  it('claims neither: not that the assistant is missing, and not that there is something to install', async () => {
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
    expect(document.body.textContent).not.toMatch(/assistant is not available|install/i);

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
  it('says in the conversation area that the assistant is not available yet, and why', async () => {
    await renderInstalledSystem();

    const main = within(screen.getByRole('main', { name: 'Conversation' }));
    expect(main.getByRole('heading', { level: 2, name: 'The assistant is not available yet.' })).toBeInTheDocument();
    expect(main.getByText(/no model to talk to/)).toBeInTheDocument();
  });

  it('promises no guarantee that this build does not have: approvals, where data lives, what runs where', async () => {
    await renderInstalledSystem();

    // There is no approval flow, storage, memory or model runtime yet. Wording like this may appear once the feature
    // exists and a test exercises it (THREAT_MODEL section 3, PHASE1_PLAN definition of done), not before.
    const unbuiltGuarantees = /approv|cloud|stored|memory|encrypt|locally|\bsecure|\bsafe\b|\bprivate data/i;
    const visibleText = document.body.textContent ?? '';

    expect(visibleText).not.toMatch(unbuiltGuarantees);
    expect(visibleText).toContain('The assistant is not available yet.'); // the page was rendered and read
  });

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
    expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual(['Send']);
    expect(screen.getAllByRole('textbox')).toHaveLength(1);
  });

  it('has one landmark for each part of the shell, and a named status region', async () => {
    await renderInstalledSystem();

    expect(screen.getByRole('banner')).toBeInTheDocument();
    expect(screen.getByRole('main')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'System status' })).toBeInTheDocument();
  });
});
