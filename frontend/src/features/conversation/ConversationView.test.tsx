import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from '../../App';
import { GROWING_INTERVAL_MS, STORING_MS } from '../../hooks/useConversation';
import { MAX_MESSAGE_LENGTH } from '../../services/conversations';
import { FAILED, LOADING, NONE, READY } from '../../test/assistant-fakes';
import { answer, type FakeBackend, fakeBackend, question, refusal, stored } from '../../test/conversation-fakes';
import { makeClient } from '../../test/fakes';
import { partsOf } from './messageParts';

// The real thing, but counted: taking a message apart is what drawing it again begins with.
vi.mock('./messageParts', async (importOriginal) => {
  const original = await importOriginal<typeof import('./messageParts')>();
  return { partsOf: vi.fn(original.partsOf) };
});

async function advance(ms: number): Promise<void> {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** The page of an installed system, once it knows what there is. */
async function start(backend: FakeBackend = fakeBackend()) {
  const { container } = render(<App client={makeClient(backend.fetch)} />);
  await advance(0);
  /** Lets the backend do something, and gives the page the time to show it. */
  const hear = async (happens: () => void) => {
    happens();
    await advance(GROWING_INTERVAL_MS);
  };
  return { backend, container, hear };
}

const box = () => screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Message' });
const button = (name: string) => screen.getByRole('button', { name });
const area = (name: string) => screen.getByRole('region', { name });
/** What a person sees of the messages, one text for each of them. */
const messages = () => screen.queryAllByRole('listitem').map((entry) => entry.textContent);

function type(text: string): void {
  fireEvent.change(box(), { target: { value: text } });
}

async function pressEnter(init: KeyboardEventInit = {}): Promise<boolean> {
  const goesOn = fireEvent.keyDown(box(), { key: 'Enter', ...init });
  await advance(0);
  return goesOn;
}

async function press(name: string): Promise<void> {
  fireEvent.click(button(name));
  await advance(0);
}

/** A question that the backend has taken, and whose answer has begun. */
async function ask(text = 'How long do I boil an egg?', said = 'About ') {
  const page = await start();
  type(text);
  await pressEnter();
  await page.hear(() => page.backend.answer.begin());
  await page.hear(() => page.backend.answer.say(said));
  return page;
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('before the first message', () => {
  it('says that a model has to be chosen, and the first control leads to the models', async () => {
    const { container } = await start(fakeBackend({ assistant: NONE }));
    const heading = screen.getByRole('heading', { level: 2, name: 'Choose a model to begin' });
    expect(heading).toHaveFocus();
    expect(box()).toBeDisabled();
    expect(box()).toHaveAccessibleDescription('Messaging is off until a model is loaded.');

    // Tab goes to the next control that is not off: that is the button, wherever the focus was before.
    const controls = container.querySelectorAll<HTMLElement>('button:enabled, textarea:enabled, [tabindex="0"]');
    expect(controls[0]).toBe(button('Models'));
    expect(heading.compareDocumentPosition(button('Models'))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    await press('Models');
    expect(screen.getByRole('main', { name: 'Models' })).toBeInTheDocument();
  });

  it('says that a model is ready, and one can write at once', async () => {
    await start();
    expect(screen.getByRole('heading', { level: 2, name: 'Talk to Toy model' })).toBeInTheDocument();
    expect(box()).toBeEnabled();
    expect(box()).toHaveFocus();
    expect(screen.queryByRole('button', { name: 'New conversation' })).not.toBeInTheDocument();
  });

  it('gives the message box the focus as soon as the model is loaded, but not to somebody who is elsewhere', async () => {
    const { backend } = await start(fakeBackend({ assistant: LOADING }));
    expect(screen.getByRole('heading', { level: 2, name: 'Loading Toy model' })).toHaveFocus();
    expect(box()).toHaveAccessibleDescription('You can write as soon as the model is loaded.');
    backend.assistant = READY;
    await advance(1_000);
    expect(box()).toHaveFocus();
  });

  it('leaves the focus with somebody who has gone on to something else', async () => {
    const { backend } = await start(fakeBackend({ assistant: LOADING }));
    button('Earlier conversations').focus();
    backend.assistant = READY;
    await advance(1_000);
    expect(box()).toBeEnabled();
    expect(button('Earlier conversations')).toHaveFocus();
  });

  it('says why the last model is not there', async () => {
    await start(fakeBackend({ assistant: FAILED }));
    const main = within(screen.getByRole('main'));
    expect(main.getByRole('heading', { level: 2, name: 'Choose a model to begin' })).toBeInTheDocument();
    expect(main.getByText(/^Toy model is not running\. There was not enough memory for it\./)).toBeInTheDocument();
    expect(box()).toBeDisabled();
  });
});

describe('writing and sending', () => {
  it('sends with Enter, begins a new line with Shift+Enter, and leaves a word that is being put together alone', async () => {
    const { backend } = await start();
    type('Hello');
    expect(await pressEnter({ shiftKey: true })).toBe(true);
    expect(await pressEnter({ isComposing: true })).toBe(true);
    expect(backend.bodies).toEqual([]);
    expect(await pressEnter()).toBe(false);
    expect(backend.bodies).toEqual([{ conversation_id: null, content: 'Hello' }]);
  });

  it('sends with the button as well, but nothing that is blank or too long', async () => {
    const { backend } = await start();
    expect(button('Send')).toBeDisabled();
    type(' \n ');
    expect(button('Send')).toBeDisabled();
    expect(await pressEnter()).toBe(false);
    type('x'.repeat(MAX_MESSAGE_LENGTH + 1));
    expect(button('Send')).toBeDisabled();
    expect(box()).toHaveAccessibleDescription(/^This message is too long/);
    await pressEnter();
    expect(backend.bodies).toEqual([]);
    type('Hello');
    await press('Send');
    expect(backend.bodies).toHaveLength(1);
  });

  it('shows the question once the backend has it, and until then keeps it in the box', async () => {
    const { backend, hear } = await start();
    type('Hello');
    await pressEnter();
    expect(box()).toBeDisabled();
    expect(box()).toHaveValue('Hello');
    expect(box()).toHaveAccessibleDescription('Sending.');
    expect(messages()).toEqual([]);
    await hear(() => backend.answer.begin());
    expect(box()).toHaveValue('');
    expect(messages()).toEqual(['YouHello', 'Toy modelReading']);
    expect(box()).toHaveAccessibleDescription('An answer is being written.');
  });

  it('gives a message back that was refused, with the reason beside it, and the focus to go on', async () => {
    const { backend } = await start();
    backend.answers['POST /v1/messages'] = () =>
      refusal(422, 'message_refused', 'This message is too long for this model.');
    type('A long story');
    await pressEnter();
    expect(screen.getByRole('alert')).toHaveTextContent('This message is too long for this model.');
    expect(box()).toHaveAccessibleDescription('This message is too long for this model.');
    expect(box()).toHaveValue('A long story');
    expect(box()).toBeEnabled();
    expect(box()).toHaveFocus();
    type('A shorter story');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('looks at once how the model is when it was not ready', async () => {
    const { backend } = await start();
    backend.answers['POST /v1/messages'] = () => refusal(409, 'assistant_not_ready');
    backend.assistant = FAILED;
    type('Hello');
    await pressEnter();
    expect(within(screen.getByRole('banner')).getByText('Model failed')).toBeInTheDocument();
    expect(box()).toBeDisabled();
    expect(box()).toHaveValue('Hello');
  });
});

describe('an answer', () => {
  it('grows word by word, and is there to stay when it is finished', async () => {
    const { backend, container, hear } = await ask('How long?', 'About ');
    expect(messages()).toEqual(['YouHow long?', 'Toy modelAbout ']);
    const entry = container.querySelector('.message:last-child');
    await hear(() => backend.answer.say('seven minutes.'));
    expect(messages().at(-1)).toBe('Toy modelAbout seven minutes.');
    await hear(() => backend.answer.end());
    expect(messages()).toEqual(['YouHow long?', 'Toy modelAbout seven minutes.']);
    // It is still the same element: nothing jumps when the last word is there.
    expect(container.querySelector('.message:last-child')).toBe(entry);
    expect(box()).toBeEnabled();
  });

  it('is thought about first by some models', async () => {
    const { backend, hear } = await ask('How long?', '');
    await hear(() => backend.answer.think('Let me see. '));
    expect(messages().at(-1)).toBe('Toy modelThinking');
    await hear(() => backend.answer.say('Seven.'));
    expect(messages().at(-1)).toBe('Toy modelSeven.');
  });

  it('is read out by a screen reader once, when it is finished', async () => {
    const { backend, hear } = await ask('How long?', 'About ');
    const spoken = () =>
      screen
        .getAllByRole('status')
        .map((region) => region.textContent)
        .filter((text) => text?.includes('About'));
    expect(spoken()).toEqual([]);
    expect(area('How long?')).not.toHaveAttribute('aria-live');
    await hear(() => backend.answer.say('seven minutes.'));
    expect(spoken()).toEqual([]);
    await hear(() => backend.answer.end());
    expect(spoken()).toEqual(['Toy model: About seven minutes.']);
    type('Thanks');
    await pressEnter();
    expect(spoken()).toEqual([]);
  });

  it('draws only itself again while it grows, and nothing at all while the person types', async () => {
    const backend = fakeBackend({ conversations: [stored()] });
    const { hear } = await start(backend);
    await press('Earlier conversations');
    await press('Open How long do I boil an egg?');
    type('And hard?');
    await pressEnter();
    await hear(() => backend.answer.begin());
    vi.mocked(partsOf).mockClear();
    await hear(() => backend.answer.say('Ten '));
    await hear(() => backend.answer.say('minutes.'));
    expect(vi.mocked(partsOf).mock.calls).toEqual([['Ten '], ['Ten minutes.']]);
    await hear(() => backend.answer.end());
    vi.mocked(partsOf).mockClear();
    type('Thanks');
    expect(partsOf).not.toHaveBeenCalled();
  });

  it('can be stopped, and says so', async () => {
    const { backend, hear } = await ask('How long?', 'About ');
    expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument();
    await press('Stop');
    expect(backend.asked.at(-1)).toBe('POST /v1/messages/stop');
    await hear(() => backend.answer.end({ state: 'stopped' }));
    expect(messages().at(-1)).toBe('Toy modelAbout Stopped.');
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument();
    expect(box()).toHaveFocus();
  });

  it('is not stopped by the second press of a double click on "Send"', async () => {
    const { backend, hear } = await start();
    type('Hello');
    fireEvent.click(button('Send'), { detail: 1 });
    await advance(0);
    fireEvent.click(button('Stop'), { detail: 2 });
    await hear(() => backend.answer.begin());
    expect(backend.answer.hungUp()).toBe(false);
    expect(backend.asked).not.toContain('POST /v1/messages/stop');
  });

  it('says why it ended early, in the words of the backend, also when the next question is asked', async () => {
    const { backend, hear } = await ask('How long?', 'About ');
    await hear(() => backend.answer.end({ state: 'failed' }, 'The model has ended by itself.'));
    expect(messages().at(-1)).toBe('Toy modelAbout The model has ended by itself.');
    type('And now?');
    await pressEnter();
    await hear(() => backend.answer.begin({ left_out: 1 }));
    expect(messages()).toEqual([
      'YouHow long?',
      'Toy modelAbout The model has ended by itself.',
      'The model no longer sees 1 earlier message: the conversation is longer than it can remember.',
      'YouAnd now?',
      'Toy modelReading',
    ]);
  });

  it('shows what was stored when the connection breaks', async () => {
    const { backend, hear } = await ask('How long?', 'About seven min');
    await hear(() => backend.answer.breakOff());
    await advance(STORING_MS - GROWING_INTERVAL_MS - 1);
    expect(messages().at(-1)).toBe('Toy modelAbout seven min');
    backend.conversations[0]?.messages.push(answer({ content: 'About seven', state: 'stopped' }));
    await advance(1);
    expect(messages().at(-1)).toBe('Toy modelAbout sevenStopped.');
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The connection broke. This is all that was stored of the answer.',
    );
    expect(box()).toBeEnabled();
  });

  it('is not HTML, whatever the model writes', async () => {
    const { container } = await ask('Show me', '<img src=x onerror=alert(1)>\n```\n<script>\n```');
    expect(messages().at(-1)).toBe('Toy model<img src=x onerror=alert(1)><script>');
    expect(container.querySelector('img, script')).toBeNull();
  });
});

describe('the focus', () => {
  it('goes to the messages while an answer is written, so that keys scroll them, and back when it is finished', async () => {
    const { backend, hear } = await ask('How long?');
    expect(area('How long?')).toHaveFocus();
    await hear(() => backend.answer.end());
    expect(box()).toHaveFocus();
  });

  it('stays with somebody who has gone on to a button, or who reads further up', async () => {
    const { backend, hear } = await ask('How long?');
    button('New conversation').focus();
    await hear(() => backend.answer.end());
    expect(button('New conversation')).toHaveFocus();

    type('And now?');
    box().focus();
    await pressEnter();
    await hear(() => backend.answer.begin());
    const reading = area('How long?');
    expect(reading).toHaveFocus();
    // As a browser would when the person scrolls up: jsdom has no heights of its own.
    Object.defineProperty(reading, 'scrollHeight', { value: 900 });
    reading.scrollTop = 500;
    fireEvent.scroll(reading);
    reading.scrollTop = 100;
    fireEvent.scroll(reading);
    await hear(() => backend.answer.end());
    expect(reading).toHaveFocus();
  });
});

describe('several conversations', () => {
  it('begins a new one, and what was typed stays in the box', async () => {
    const { backend, hear } = await ask('How long?');
    await hear(() => backend.answer.end());
    type('Something else');
    await press('New conversation');
    expect(messages()).toEqual([]);
    expect(screen.getByRole('heading', { level: 2, name: 'Talk to Toy model' })).toBeInTheDocument();
    expect(box()).toHaveValue('Something else');
    expect(box()).toHaveFocus();
    await pressEnter();
    expect(backend.bodies.at(-1)).toEqual({ conversation_id: null, content: 'Something else' });
  });

  it('gives the focus to the heading when nothing can be written in the new one', async () => {
    const { backend } = await start(fakeBackend({ assistant: NONE, conversations: [stored()] }));
    await press('Earlier conversations');
    await press('Open How long do I boil an egg?');
    expect(area('How long do I boil an egg?')).toHaveFocus();
    expect(messages()).toEqual([`You${question().content}`, `Toy model${answer().content}`]);
    await press('New conversation');
    expect(screen.getByRole('heading', { level: 2, name: 'Choose a model to begin' })).toHaveFocus();
    expect(backend.bodies).toEqual([]);
  });

  it('lets an answer go on while the person looks at other pages, and says so in another conversation', async () => {
    const { backend, hear } = await ask('How long?', 'About ');
    await press('Models');
    await hear(() => backend.answer.say('seven '));
    await press('Back');
    expect(messages().at(-1)).toBe('Toy modelAbout seven ');
    expect(area('How long?')).toHaveFocus();

    await press('New conversation');
    expect(messages()).toEqual([]);
    expect(box()).toBeDisabled();
    expect(box()).toHaveAccessibleDescription('An answer is being written in another conversation.');
    await press('Stop');
    await hear(() => backend.answer.end({ state: 'stopped' }));
    expect(messages()).toEqual([]);
    expect(box()).toBeEnabled();
    expect(box()).toHaveFocus();
  });
});
