import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../services/api-error';
import type { Assistant } from '../../services/assistant';
import { NONE, UNAVAILABLE } from '../../test/assistant-fakes';
import { jsonResponse, makeClient } from '../../test/fakes';
import {
  COPYING,
  disc,
  type FakeModelStore,
  fakeModelStore,
  importing,
  model,
  modelOnDisc,
  storeRefusal,
} from '../../test/models-fakes';
import { ModelsPage } from './ModelsPage';

const inState = (state: Assistant['state'], file = 'llama.gguf', message = ''): Assistant => ({
  state,
  model: { file, name: 'Llama 3.2 3B' },
  message,
});

/** The page, and `say`: what the shell around it hears about the assistant from then on. */
function renderPage(store: FakeModelStore, assistant: Assistant | null = NONE) {
  const [client, onBack] = [makeClient(store.fetch), vi.fn()];
  const onUse = vi.fn<(file: string) => Promise<void>>(async () => {});
  const onStopUsing = vi.fn<() => Promise<void>>(async () => {});
  const page = (now: Assistant | null) => (
    <ModelsPage client={client} onBack={onBack} assistant={now} onUse={onUse} onStopUsing={onStopUsing} />
  );
  const { rerender } = render(page(assistant));
  const say = async (now: Assistant) => {
    await act(async () => rerender(page(now)));
  };
  return { onBack, onUse, onStopUsing, say };
}

const button = (name: string) => screen.getByRole('button', { name });
const deletes = (store: FakeModelStore) => store.asked.filter((route) => route.startsWith('DELETE'));
const listLooks = (store: FakeModelStore) => store.asked.filter((route) => route === 'GET /v1/models').length;

const BROKEN = model({
  file: 'b.gguf',
  name: 'Broken',
  context_length: null,
  sha256: null,
  fit: null,
  message: 'It is damaged.',
});

const here = async () => within(await screen.findByRole('region', { name: 'On this computer' }));
const onDiscs = async () => within(await screen.findByRole('region', { name: 'In the disc drive' }));
const discLooks = (store: FakeModelStore) => store.asked.filter((route) => route === 'GET /v1/models/discs').length;

describe('a model one cannot talk to', () => {
  it('says so, can be deleted, and is not offered for use', async () => {
    const message = 'This model does not talk. It turns texts into numbers for their meaning.';
    renderPage(fakeModelStore({ models: [model({ context_length: null, fit: null, message })] }));
    const [entry] = (await here()).getAllByRole('listitem');
    expect(entry).toHaveTextContent(message);
    expect(button('Delete Llama 3.2 3B')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Use / })).not.toBeInTheDocument();
  });
});

describe('the models that are here', () => {
  it('says that there is none yet', async () => {
    renderPage(fakeModelStore());
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
    expect(await screen.findByText('No model yet.')).toBeInTheDocument();
  });

  it('shows of each what it is called, its file and size, since when, whether it fits, and its checksum', async () => {
    const tried = model({ file: 'c.gguf', name: 'Tried', tasks: { asked: 5, kept: 5, right: 4 } });
    renderPage(fakeModelStore({ models: [model(), BROKEN, tried] }));
    const entries = (await here()).getAllByRole('listitem');
    expect(entries).toHaveLength(3);
    const [first, second, third] = entries;
    expect(first).toHaveTextContent(
      'Llama 3.2 3Bllama.gguf, 2.0 GiB, here since 26 December 2026This model fits: it needs 3.0 GiB',
    );
    expect(third).toHaveTextContent('26 December 2026, understood 4 of 5 test tasksThis model fits');
    expect(within(first as HTMLElement).getByText('Checksum')).toBeInTheDocument();
    expect(first).toHaveTextContent(/ab12 ab12 ab12/);
    expect(second).toHaveTextContent('It is damaged.');
    expect(within(second as HTMLElement).queryByText('Checksum')).not.toBeInTheDocument();
  });

  it('asks before it deletes one, and can be told to keep it', async () => {
    const store = fakeModelStore({ models: [model()] });
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Llama 3.2 3B' }));
    const question = screen.getByRole('group', { name: 'Delete Llama 3.2 3B?' });
    expect(question).toHaveFocus();
    fireEvent.click(within(question).getByRole('button', { name: 'Keep it' }));
    expect(question).not.toBeInTheDocument();
    expect(deletes(store)).toEqual([]);
    expect(button('Delete Llama 3.2 3B')).toHaveFocus(); // it is back, and so is the focus

    fireEvent.click(button('Delete Llama 3.2 3B'));
    fireEvent.click(button('Delete it'));
    expect(await screen.findByText('No model yet.')).toBeInTheDocument();
    expect(deletes(store)).toEqual(['DELETE /v1/models/llama.gguf']);
    await waitFor(() => expect(screen.getByRole('heading', { name: 'On this computer' })).toHaveFocus());
  });

  it('says when one could not be deleted, and leaves the question open', async () => {
    const store = fakeModelStore({ models: [model()] });
    store.answers['DELETE /v1/models/llama.gguf'] = () => new Response('', { status: 502 });
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Llama 3.2 3B' }));
    button('Delete it').focus();
    fireEvent.click(button('Delete it'));
    fireEvent.click(button('Keep it')); // too late, and not to be promised any more
    expect(await screen.findByRole('alert')).toHaveTextContent('It could not be deleted.');
    expect(listLooks(store)).toBe(2); // the list was asked whether that is true
    expect(button('Delete it')).toHaveFocus();
    expect(button('Delete it')).toHaveAttribute('aria-disabled', 'false');
  });

  it('believes the list when only the answer to the deletion got lost', async () => {
    const store = fakeModelStore({ models: [model(), BROKEN], discs: [] });
    store.answers['DELETE /v1/models/llama.gguf'] = () => {
      store.models = [BROKEN];
      return Promise.reject(new TypeError('Failed to fetch'));
    };
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Llama 3.2 3B' }));
    fireEvent.click(button('Delete it'));
    await waitFor(() => expect(screen.queryByText('Llama 3.2 3B')).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('heading', { name: 'On this computer' })).toHaveFocus());
  });

  it('takes the focus from nobody when a model disappears', async () => {
    const store = fakeModelStore({ models: [model(), BROKEN], discs: [] });
    renderPage(store);
    await screen.findByText('Broken');
    button('Look again').focus();
    store.models = [BROKEN];
    fireEvent.click(button('Look again'));
    await waitFor(() => expect(screen.queryByText('Llama 3.2 3B')).not.toBeInTheDocument());
    expect(button('Look again')).toHaveFocus();
  });

  it('cannot be mistaken for each other when two have the same name', async () => {
    const large = model({ file: 'llama-q8.gguf' });
    renderPage(fakeModelStore({ models: [model(), large, BROKEN], discs: [] }));
    const entries = await here();
    const names = entries.getAllByRole('button').map((one) => one.getAttribute('aria-label'));
    expect(names).toEqual([
      'Use Llama 3.2 3B (llama.gguf)',
      'Delete Llama 3.2 3B (llama.gguf)',
      'Use Llama 3.2 3B (llama-q8.gguf)',
      'Delete Llama 3.2 3B (llama-q8.gguf)',
      'Delete Broken',
    ]);
    expect(entries.getByText(/^llama-q8\.gguf, 2\.0 GiB/)).toBeInTheDocument();
    fireEvent.click(button('Delete Llama 3.2 3B (llama-q8.gguf)'));
    expect(screen.getByRole('group', { name: 'Delete Llama 3.2 3B (llama-q8.gguf)?' })).toBeInTheDocument();
  });

  it('says when the list cannot be had, and shows it as soon as it can', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore({ models: [model()] });
    store.answers['GET /v1/models'] = () => new Response('', { status: 503 });
    renderPage(store);
    expect(await screen.findByRole('alert')).toHaveTextContent('The models could not be listed.');
    delete store.answers['GET /v1/models'];
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect((await here()).getByText('Llama 3.2 3B')).toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe('using a model', () => {
  it('is offered for every model that can be used, also for one that seems too large: the backend decides', async () => {
    const large = model({ file: 'large.gguf', name: 'Large', fit: 'too large', message: 'It is too large.' });
    renderPage(fakeModelStore({ models: [model(), large, BROKEN], discs: [] }));
    const names = (await here()).getAllByRole('button').map((one) => one.getAttribute('aria-label'));
    expect(names.filter((name) => name?.startsWith('Use'))).toEqual(['Use Llama 3.2 3B', 'Use Large']);
  });

  it('goes from being loaded to being in use, on the button that was pressed, and can be ended there', async () => {
    const store = fakeModelStore({ models: [model()] });
    const { onUse, onStopUsing, say } = renderPage(store);
    const use = await screen.findByRole('button', { name: 'Use Llama 3.2 3B' });
    use.focus();
    fireEvent.click(use);
    expect(onUse).toHaveBeenCalledExactlyOnceWith('llama.gguf');

    await say(inState('loading'));
    const entry = (await here()).getByRole('listitem');
    expect(entry).toHaveTextContent('Being loaded. This can take some minutes. To delete it, stop using it first.');
    expect(entry).not.toHaveTextContent('This model fits');
    expect(button('Stop using Llama 3.2 3B')).toHaveFocus();
    expect(screen.queryByRole('button', { name: /^Delete/ })).not.toBeInTheDocument();

    await say(inState('ready'));
    expect(entry).toHaveTextContent('In use. To delete it, stop using it first.');
    fireEvent.click(button('Stop using Llama 3.2 3B'));
    expect(onStopUsing).toHaveBeenCalledTimes(1);

    await say(NONE);
    expect(button('Use Llama 3.2 3B')).toHaveFocus();
    expect(button('Delete Llama 3.2 3B')).toBeInTheDocument();
    expect(entry).toHaveTextContent('This model fits');
  });

  it('says why it failed, and can be tried again or left alone', async () => {
    const reason =
      'It could not be loaded. It may be too new for this system, damaged, or too large for the free memory.';
    const store = fakeModelStore({ models: [model()] });
    const { onUse, onStopUsing } = renderPage(store, inState('failed', 'llama.gguf', reason));
    expect((await here()).getByRole('listitem')).toHaveTextContent(`${reason} To delete it, stop using it first.`);
    fireEvent.click(button('Use Llama 3.2 3B'));
    expect(onUse).toHaveBeenCalledTimes(1);

    await waitFor(() => expect(button('Stop using Llama 3.2 3B')).toHaveAttribute('aria-disabled', 'false'));
    button('Stop using Llama 3.2 3B').focus();
    fireEvent.click(button('Stop using Llama 3.2 3B'));
    expect(onStopUsing).toHaveBeenCalledTimes(1);
    expect(button('Use Llama 3.2 3B')).toHaveFocus(); // the one that was pressed goes away
  });

  it('shows why it is refused beside the button, in the words of the backend, until something else is tried', async () => {
    const large = model({ file: 'large.gguf', name: 'Large', fit: 'too large', message: 'It is too large.' });
    const { onUse } = renderPage(fakeModelStore({ models: [model(), large] }));
    const detail = 'It is too large. Llama 3.2 3B is here and fits.';
    onUse.mockRejectedValueOnce(new ApiError('http', 'x', { status: 422, code: 'model_refused', detail }));
    const use = await screen.findByRole('button', { name: 'Use Large' });
    use.focus();
    fireEvent.click(use);
    const problem = await screen.findByRole('alert');
    expect(problem).toHaveTextContent(detail);
    expect(screen.getByText('Large').closest('li')).toContainElement(problem);
    expect(use).toHaveFocus();

    fireEvent.click(button('Use Llama 3.2 3B'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await act(async () => {});
  });

  it('forgets a refusal with a new look, and closes a question that was left open', async () => {
    const { onUse } = renderPage(fakeModelStore({ models: [model(), BROKEN] }));
    onUse.mockRejectedValueOnce(new ApiError('timeout', 'x'));
    fireEvent.click(await screen.findByRole('button', { name: 'Use Llama 3.2 3B' }));
    await screen.findByRole('alert');
    fireEvent.click(button('Delete Broken'));
    fireEvent.click(button('Look again'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(button('Delete Broken')).toBeInTheDocument();
    await screen.findByRole('list', { name: 'On the disc MODELS' });
  });

  it.each([
    [new ApiError('http', 'x', { status: 409, code: 'assistant_busy' }), 'An answer is being written.'],
    [new ApiError('timeout', 'x'), 'The assistant service did not answer.'],
  ])('says why it could not be ended: %s', async (error, words) => {
    const { onStopUsing } = renderPage(fakeModelStore({ models: [model()] }), inState('ready'));
    onStopUsing.mockRejectedValueOnce(error);
    fireEvent.click(await screen.findByRole('button', { name: 'Stop using Llama 3.2 3B' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(words);
  });

  it('has nothing to complain about when only the answer got lost and the model is being loaded', async () => {
    const { onUse, say } = renderPage(fakeModelStore({ models: [model()] }));
    onUse.mockRejectedValueOnce(new ApiError('network', 'x'));
    fireEvent.click(await screen.findByRole('button', { name: 'Use Llama 3.2 3B' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The assistant service did not answer.');
    await say(inState('loading'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText(/^Being loaded\./)).toBeInTheDocument();
  });

  it('listens to one press at a time: not to another before the answer, nor to the second of a double click', async () => {
    const { onUse, onStopUsing, say } = renderPage(fakeModelStore({ models: [model()] }));
    let answer = () => {};
    onUse.mockReturnValueOnce(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    const use = await screen.findByRole('button', { name: 'Use Llama 3.2 3B' });
    use.focus();
    fireEvent.click(use);
    expect(use).toHaveAttribute('aria-disabled', 'true');
    expect(use).toBeEnabled(); // or it would lose the focus
    fireEvent.click(use);
    expect(onUse).toHaveBeenCalledTimes(1);

    await act(async () => answer());
    await say(inState('loading'));
    fireEvent.click(button('Stop using Llama 3.2 3B'), { detail: 2 });
    expect(onStopUsing).not.toHaveBeenCalled();
  });

  it('is not possible while the engine does not answer, and the page says so', async () => {
    renderPage(fakeModelStore({ models: [model()] }), UNAVAILABLE);
    const words = `No model can be used at the moment. ${UNAVAILABLE.message}`;
    expect((await here()).getByText(words)).toBeInTheDocument();
  });

  it('is not forgotten while the engine does not answer: the model must not be deleted then either', async () => {
    renderPage(fakeModelStore({ models: [model()] }), inState('unavailable', 'llama.gguf', 'The engine is silent.'));
    const entry = (await here()).getByRole('listitem');
    expect(entry).toHaveTextContent('The engine is silent. To delete it, stop using it first.');
    expect(screen.queryByRole('button', { name: /^Delete/ })).not.toBeInTheDocument();
    expect(button('Stop using Llama 3.2 3B')).toBeInTheDocument();
  });

  it('is not claimed of any model as long as nobody has said which one it is', async () => {
    renderPage(fakeModelStore({ models: [model()] }), null);
    expect(await screen.findByRole('button', { name: 'Use Llama 3.2 3B' })).toBeInTheDocument();
    expect(screen.queryByText(/^In use/)).not.toBeInTheDocument();
  });
});

describe('what lies in the disc drives', () => {
  it('offers what can be brought in, and says of the rest why not', async () => {
    const letter = modelOnDisc({
      path: 'letter.gguf',
      name: 'letter',
      reason: 'not-a-model',
      message: 'No model.',
      fit: null,
    });
    const large = modelOnDisc({ path: 'large.gguf', name: 'Large', fit: 'too large', message: 'It is too large.' });
    renderPage(fakeModelStore({ discs: [disc({ models: [modelOnDisc(), letter, large], more: 2 })] }));
    const discs = await onDiscs();
    const list = await discs.findByRole('list', { name: 'On the disc MODELS' });
    expect(
      within(list)
        .getAllByRole('button')
        .map((button) => button.getAttribute('aria-label')),
    ).toEqual(['Bring in Llama 3.2 3B', 'Bring in Large']);
    expect(within(list).getByText('No model.')).toBeInTheDocument();
    expect(within(list).getByText('Llama.gguf, 2.0 GiB')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /letter/ })).not.toBeInTheDocument();
    expect(discs.getByText(/^2 more on this disc are not shown/)).toBeInTheDocument();
  });

  it.each([
    ['no drive at all', [], 'This computer has no disc drive.'],
    [
      'an empty drive',
      [disc({ reason: 'no-disc', message: 'There is no disc in this drive.', models: [] })],
      'There is no disc in this drive.',
    ],
    ['a disc without a model', [disc({ label: 'HOLIDAY', models: [] })], 'There is no model on the disc HOLIDAY.'],
    ['one that has no name either', [disc({ label: '', models: [] })], 'There is no model on the disc.'],
  ])('says so when there is %s, and how a model gets on a disc', async (_name, discs, words) => {
    renderPage(fakeModelStore({ discs }));
    expect(await screen.findByText(words)).toBeInTheDocument();
    const section = await onDiscs();
    expect(section.getByText(/put its file \(\.gguf\) into an image \(\.iso\)/)).toBeInTheDocument();
    expect(section.queryByRole('button')).not.toBeInTheDocument();
  });

  it('looks again when it is told to, and says when nobody answers', async () => {
    const store = fakeModelStore({ discs: [] });
    renderPage(store);
    await screen.findByText('This computer has no disc drive.');
    store.discs = [disc()];
    fireEvent.click(screen.getByRole('button', { name: 'Look again' }));
    expect(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' })).toBeInTheDocument();

    store.answers['GET /v1/models/discs'] = () => new Response('', { status: 502 });
    fireEvent.click(screen.getByRole('button', { name: 'Look again' }));
    expect(await screen.findByText(/The model store did not answer/)).toBeInTheDocument();
  });
});

describe('bringing a model in', () => {
  it('cannot go wrong because two on the disc have the same name', async () => {
    const other = modelOnDisc({ path: 'folder/Llama-q8.gguf' });
    const store = fakeModelStore({ discs: [disc({ models: [modelOnDisc(), other] })] });
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B (folder/Llama-q8.gguf)' }));
    await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    expect(store.bodies).toEqual([{ drive: 'sr0', path: 'folder/Llama-q8.gguf', size_bytes: other.size_bytes }]);
  });

  it('goes from the button over the progress to the list, and the discs are read again then', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore();
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    const progress = await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    expect(store.bodies).toEqual([{ drive: 'sr0', path: 'Llama.gguf', size_bytes: modelOnDisc().size_bytes }]);
    await waitFor(() => expect(progress).toHaveFocus());
    expect(progress).toHaveTextContent('Bringing in Llama 3.2 3B: 512 MiB of 2.0 GiB');
    expect(screen.getByRole('progressbar', { name: 'Done so far' })).toHaveAttribute(
      'value',
      String(COPYING.copied_bytes),
    );
    expect(screen.getByRole('button', { name: 'Bring in Llama 3.2 3B' })).toBeDisabled();

    store.importing = { ...COPYING, copied_bytes: COPYING.size_bytes };
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(progress).toHaveTextContent('Bringing in Llama 3.2 3B: checking it');

    const looks = discLooks(store);
    store.importing = { ...COPYING, phase: 'done', compared: true };
    store.models = [model()];
    store.discs = [disc({ models: [modelOnDisc({ reason: 'already-there', message: 'It is here already.' })] })];
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    const end = screen.getByText('Llama 3.2 3B is here. Its checksum matches the one on the disc.');
    expect(end).toHaveFocus(); // what had it is gone
    expect((await here()).getAllByRole('listitem')).toHaveLength(1);
    expect(await screen.findByText('It is here already.')).toBeInTheDocument();
    expect(discLooks(store)).toBe(looks + 1);
    vi.useRealTimers();
  });

  it('can be stopped', async () => {
    const store = fakeModelStore();
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(await screen.findByText('Stopped. Nothing of Llama 3.2 3B was kept.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bring in Llama 3.2 3B' })).toBeEnabled();
  });

  it('says why the store refuses, in its own words, and the page can be used on', async () => {
    const other = modelOnDisc({ path: 'other.gguf', name: 'Other' });
    const store = fakeModelStore({ discs: [disc({ models: [modelOnDisc(), other] })] });
    store.answers['POST /v1/models/import'] = () => storeRefusal('no-room', 'There is not enough room on the disk.');
    renderPage(store);
    const bringIn = await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' });
    bringIn.focus();
    fireEvent.click(bringIn);
    const problem = await screen.findByRole('alert');
    expect(problem).toHaveTextContent('There is not enough room on the disk.');
    expect(bringIn.closest('li')).toContainElement(problem);
    expect(bringIn).toBeEnabled();
    expect(bringIn).toHaveFocus();

    fireEvent.click(screen.getByRole('button', { name: 'Bring in Other' }));
    await waitFor(() => expect(bringIn.closest('li')).not.toHaveTextContent('There is not enough room on the disk.'));
    expect(await screen.findByRole('alert')).toBe(
      within(screen.getByText('Other').closest('li') as HTMLElement).getByRole('alert'),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Look again' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('shows the progress although the answer to the start got lost', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/models/import'] = () => {
      store.importing = COPYING;
      return Promise.reject(new TypeError('Failed to fetch'));
    };
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    expect(await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument(); // it did begin, so nobody has to try again
  });

  it('that somebody has begun before is shown without taking the focus', async () => {
    renderPage(fakeModelStore({ importing: COPYING }));
    const progress = await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    expect(progress).not.toHaveFocus();
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
  });

  it('says that nobody answers while it goes on, and goes on asking', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore({ importing: COPYING });
    renderPage(store);
    await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    store.answers['GET /v1/models'] = () => Promise.reject(new TypeError('Failed to fetch'));
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByRole('alert')).toHaveTextContent('Nobody says how far it is at the moment.');
    delete store.answers['GET /v1/models'];
    await act(() => vi.advanceTimersByTimeAsync(2_000));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    vi.useRealTimers();
  });
});

describe('how the last one ended', () => {
  const failed = { ...COPYING, phase: 'failed' as const, message: 'The file is damaged.' };

  it('stays on the page when it failed, because nothing else says why the model is not here', async () => {
    renderPage(fakeModelStore({ importing: failed }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Llama 3.2 3B was not brought in. The file is damaged.');
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
  });

  it('is not a riddle when the store was started again in the middle and knows nothing of it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore();
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    store.importing = importing();
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Llama 3.2 3B was not brought in. The model store was interrupted. Try again.',
    );
    expect(screen.getByRole('button', { name: 'Bring in Llama 3.2 3B' })).toBeEnabled();
    vi.useRealTimers();
  });

  it('takes the focus from nobody who has gone on to something else', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const store = fakeModelStore();
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    const progress = await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    await waitFor(() => expect(progress).toHaveFocus());
    const back = screen.getByRole('button', { name: 'Back' });
    back.focus();
    store.importing = failed;
    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.getByRole('alert')).toBeInTheDocument();
    expect(back).toHaveFocus();
    vi.useRealTimers();
  });

  it.each([
    ['done, long ago', { importing: { ...COPYING, phase: 'done' as const }, models: [model()] }],
    ['stopped, long ago', { importing: { ...COPYING, phase: 'stopped' as const } }],
    ['nothing at all', { importing: importing() }],
    ['a store that does not answer', { importing: null }],
  ])('is not worth a note: %s', async (_name, state) => {
    renderPage(fakeModelStore(state));
    await screen.findByRole('list', { name: 'On the disc MODELS' });
    expect(screen.queryByText(/is here\.|Stopped|was not brought in/)).not.toBeInTheDocument();
  });
});

describe('the way back', () => {
  it('is always in sight', async () => {
    const { onBack } = renderPage(fakeModelStore());
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    expect(onBack).toHaveBeenCalledTimes(1);
    await screen.findByText('No model yet.');
  });

  it('shows names of strangers as text and nothing else', async () => {
    const name = '<img src=x onerror=alert(1)>';
    renderPage(fakeModelStore({ models: [model({ name })], discs: [disc({ label: name, models: [] })] }));
    expect((await here()).getByText(name)).toBeInTheDocument();
    expect(await screen.findByText(`There is no model on the disc ${name}.`)).toBeInTheDocument();
    expect(document.querySelector('main img')).toBeNull();
  });

  it('does not fall over a reply that is none', async () => {
    const store = fakeModelStore();
    store.answers['GET /v1/models'] = () => jsonResponse({ models: 'none' });
    renderPage(store);
    expect(await screen.findByRole('alert')).toHaveTextContent('The models could not be listed.');
  });
});
