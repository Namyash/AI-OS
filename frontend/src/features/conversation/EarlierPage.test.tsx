import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from '../../App';
import { FAILED, NONE } from '../../test/assistant-fakes';
import { type FakeBackend, fakeBackend, question, refusal, stored } from '../../test/conversation-fakes';
import { makeClient } from '../../test/fakes';

const EGGS = stored({ updated_at: new Date(2026, 11, 26, 9, 5).getTime() });
const SEA = stored({
  id: 'sea',
  title: 'Why is the sea blue',
  messages: [question({ content: 'Why?' })],
  updated_at: 1,
});

async function openPage(backend: FakeBackend): Promise<void> {
  render(<App client={makeClient(backend.fetch)} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Earlier conversations' }));
}

const entries = async () => {
  await screen.findByRole('list');
  return screen.getAllByRole('listitem').map((entry) => entry.querySelector('.earlier__about')?.textContent);
};

describe('the earlier conversations', () => {
  it('are listed as the backend orders them, each with the day and the time', async () => {
    await openPage(fakeBackend({ conversations: [EGGS, SEA] }));
    expect(screen.getByRole('heading', { level: 2, name: 'Earlier conversations' })).toHaveFocus();
    const [first, second] = await entries();
    expect(first).toBe('How long do I boil an egg?26 December 2026, 09:05');
    expect(second).toMatch(/^Why is the sea blue/);
  });

  it('can be there without a model, to be read', async () => {
    await openPage(fakeBackend({ assistant: NONE, conversations: [EGGS] }));
    fireEvent.click(await screen.findByRole('button', { name: 'Open How long do I boil an egg?' }));
    expect(await screen.findByText('About seven minutes.')).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toBeDisabled();
  });

  it('says when there is none, and leads back', async () => {
    await openPage(fakeBackend());
    expect(await screen.findByText('No conversation yet.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.getByRole('main', { name: 'Conversation' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveFocus();
  });

  it('says when they cannot be listed, and shows them as soon as they can', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const backend = fakeBackend({ conversations: [EGGS] });
    backend.answers['GET /v1/conversations'] = () => refusal(503, 'database_unavailable');
    await openPage(backend);
    expect(await screen.findByRole('alert')).toHaveTextContent('The conversations could not be listed.');
    delete backend.answers['GET /v1/conversations'];
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(await entries()).toHaveLength(1);
    vi.useRealTimers();
  });
});

describe('opening one', () => {
  it('shows its messages, and one can go on with it', async () => {
    const backend = fakeBackend({ conversations: [EGGS, SEA] });
    await openPage(backend);
    fireEvent.click(await screen.findByRole('button', { name: 'Open Why is the sea blue' }));
    expect(await screen.findByRole('region', { name: 'Why is the sea blue' })).toHaveTextContent('Why?');
    const box = screen.getByRole('textbox', { name: 'Message' });
    expect(box).toHaveFocus();
    fireEvent.change(box, { target: { value: 'And red?' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(backend.bodies).toEqual([{ conversation_id: 'sea', content: 'And red?' }]));
  });

  it('says when it does not work, next to the one that was meant', async () => {
    const backend = fakeBackend({ conversations: [EGGS, SEA] });
    backend.answers['GET /v1/conversations/sea'] = () => refusal(503, 'database_unavailable');
    await openPage(backend);
    fireEvent.click(await screen.findByRole('button', { name: 'Open Why is the sea blue' }));
    const problem = await screen.findByRole('alert');
    expect(problem).toHaveTextContent('It could not be opened. Try again in a moment.');
    expect(problem.closest('li')).toHaveTextContent('Why is the sea blue');
  });

  it('does not bring it up any more once the person has left the page', async () => {
    const backend = fakeBackend({ conversations: [EGGS] });
    let answer = () => {};
    backend.answers['GET /v1/conversations/eggs'] = () =>
      new Promise((resolve) => {
        answer = () => resolve(new Response(JSON.stringify(EGGS)));
      });
    await openPage(backend);
    fireEvent.click(await screen.findByRole('button', { name: 'Open How long do I boil an egg?' }));
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await act(async () => answer());
    expect(screen.getByRole('heading', { level: 2, name: 'Talk to Toy model' })).toBeInTheDocument();
  });
});

describe('deleting one', () => {
  const askToDelete = async (title: string) => {
    fireEvent.click(await screen.findByRole('button', { name: `Delete ${title}` }));
    return screen.getByRole('group', { name: 'Delete this conversation?' });
  };

  it('is asked about first, and can be left', async () => {
    const backend = fakeBackend({ conversations: [EGGS, SEA] });
    await openPage(backend);
    const ask = await askToDelete('Why is the sea blue');
    expect(ask).toHaveFocus();
    expect(ask.closest('li')).toHaveTextContent('Why is the sea blue');
    fireEvent.click(within(ask).getByRole('button', { name: 'Keep it' }));
    expect(ask).not.toBeInTheDocument();
    expect(backend.asked.some((route) => route.startsWith('DELETE'))).toBe(false);
  });

  it('takes it from the list, and the focus is not lost with it', async () => {
    const backend = fakeBackend({ conversations: [EGGS, SEA] });
    await openPage(backend);
    fireEvent.click(within(await askToDelete('Why is the sea blue')).getByRole('button', { name: 'Delete it' }));
    await waitFor(async () => expect(await entries()).toHaveLength(1));
    expect(backend.asked).toContain('DELETE /v1/conversations/sea');
    await waitFor(() => expect(screen.getByRole('region', { name: /All conversations/ })).toHaveFocus());
  });

  it('leaves the focus with somebody who has gone on to another one meanwhile', async () => {
    const backend = fakeBackend({ conversations: [EGGS, SEA] });
    let answer = () => {};
    backend.answers['DELETE /v1/conversations/sea'] = () =>
      new Promise((resolve) => {
        answer = () => {
          backend.conversations = [EGGS];
          resolve(new Response('{}'));
        };
      });
    await openPage(backend);
    fireEvent.click(within(await askToDelete('Why is the sea blue')).getByRole('button', { name: 'Delete it' }));
    const other = screen.getByRole('button', { name: 'Open How long do I boil an egg?' });
    other.focus();
    await act(async () => answer());
    await waitFor(async () => expect(await entries()).toHaveLength(1));
    expect(other).toHaveFocus();
  });

  it('says when it does not work, and leaves the question open', async () => {
    const backend = fakeBackend({ conversations: [EGGS] });
    backend.answers['DELETE /v1/conversations/eggs'] = () => refusal(503, 'database_unavailable');
    await openPage(backend);
    const ask = await askToDelete('How long do I boil an egg?');
    fireEvent.click(within(ask).getByRole('button', { name: 'Delete it' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('It could not be deleted. Try again in a moment.');
    expect(ask).toBeInTheDocument();
  });

  it('empties the page of the conversation when it was that one', async () => {
    const backend = fakeBackend({ assistant: FAILED, conversations: [EGGS] });
    await openPage(backend);
    fireEvent.click(await screen.findByRole('button', { name: 'Open How long do I boil an egg?' }));
    await screen.findByText('About seven minutes.');
    fireEvent.click(screen.getByRole('button', { name: 'Earlier conversations' }));
    fireEvent.click(within(await askToDelete('How long do I boil an egg?')).getByRole('button', { name: 'Delete it' }));
    expect(await screen.findByText('No conversation yet.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(screen.queryByText('About seven minutes.')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Choose a model to begin' })).toBeInTheDocument();
  });
});
