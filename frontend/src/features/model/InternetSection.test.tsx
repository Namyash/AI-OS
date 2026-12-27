import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { NONE } from '../../test/assistant-fakes';
import {
  download,
  downloadRefusal,
  fileThere,
  noDownloadService,
  repository,
  repositoryFiles,
} from '../../test/downloads-fakes';
import { jsonResponse, makeClient } from '../../test/fakes';
import { COPYING, type FakeModelStore, fakeModelStore, importing, model } from '../../test/models-fakes';
import { ModelsPage } from './ModelsPage';

/** Downloading a model, from the search to the list: through the whole page, because its parts have to play together. */

const FILE = 'Llama-3.2-3B-Q4.gguf';
const REPOSITORY = 'publisher/Llama-3.2-3B-GGUF';
const REQUEST = {
  repository: REPOSITORY,
  revision: repositoryFiles().revision,
  file: FILE,
  size_bytes: fileThere().size_bytes,
  sha256: fileThere().sha256,
};
const broken = download({ phase: 'failed', reason: 'no-connection', message: 'The connection broke.' });

function renderPage(store: FakeModelStore) {
  render(
    <ModelsPage
      client={makeClient(store.fetch)}
      onBack={vi.fn()}
      assistant={NONE}
      onUse={vi.fn()}
      onStopUsing={vi.fn()}
    />,
  );
}

const button = (name: string | RegExp) => screen.getByRole('button', { name });
const section = async () => within(await screen.findByRole('region', { name: 'From the internet' }));
/** The last questions that are open. (What opens to show a checksum is a group as well.) */
const questions = () => screen.queryAllByRole('group', { name: /^Download/ });
const second = () => act(() => vi.advanceTimersByTimeAsync(1_000));

/** Collects everything the page says from now on, also what is there only for a moment. */
function listen(): string[] {
  const said: string[] = [];
  const observer = new MutationObserver(() => said.push(document.body.textContent ?? ''));
  observer.observe(document.body, { childList: true, characterData: true, subtree: true });
  onTestFinished(() => observer.disconnect());
  return said;
}

async function search(words = 'llama'): Promise<void> {
  const field = await screen.findByRole('textbox', { name: 'Search for a model' });
  field.focus();
  fireEvent.change(field, { target: { value: words } });
  fireEvent.submit(field);
  await waitFor(() => expect(screen.queryByText('Asking huggingface.co.')).not.toBeInTheDocument());
}

async function showFiles(): Promise<HTMLElement> {
  await search();
  fireEvent.click(button(`Show files of ${REPOSITORY}`));
  return screen.findByRole('list', { name: `Files of ${REPOSITORY}` });
}

/** Up to the last question, which has the focus then. */
async function choose(): Promise<HTMLElement> {
  await showFiles();
  button(`Choose ${FILE}`).focus();
  fireEvent.click(button(`Choose ${FILE}`));
  return screen.getByRole('group', { name: `Download ${FILE}?` });
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('before anything goes out to the internet', () => {
  it('says whom a search asks and what is sent, and asks nobody by itself', async () => {
    const store = fakeModelStore();
    renderPage(store);
    const { getByText } = await section();
    expect(getByText(/^A search asks huggingface\.co, .* for the words you type\. Nothing else is sent/)).toBeVisible();
    await screen.findByRole('list', { name: 'On the disc MODELS' });
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(store.asked.filter((route) => !route.startsWith('GET /'))).toEqual([]);
  });

  it('says it when the download service is not there, and the rest of the page works', async () => {
    const store = fakeModelStore({ models: [model()] });
    store.answers['GET /v1/downloads'] = noDownloadService;
    renderPage(store);
    expect(await screen.findByText(/^Nothing can be downloaded at the moment/)).toBeInTheDocument();
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' })).toBeEnabled();
    expect(button('Use Llama 3.2 3B')).toBeEnabled();

    delete store.answers['GET /v1/downloads'];
    fireEvent.click(button('Look again'));
    expect(await screen.findByRole('textbox', { name: 'Search for a model' })).toBeInTheDocument();
  });
});

describe('searching', () => {
  it('sends the words, and shows of each result its licence and how often it was downloaded', async () => {
    const store = fakeModelStore({
      repositories: [repository(), repository({ id: 'somebody/x', licence: null, downloads: 1 })],
    });
    renderPage(store);
    await search('  llama 3.2 ');
    expect(store.bodies).toEqual([{ words: 'llama 3.2' }]);
    expect(screen.getByText('Shown for “llama 3.2”: 2, the most downloaded first.')).toBeInTheDocument();
    const [first, last] = within(screen.getByRole('list', { name: 'Found on huggingface.co' })).getAllByRole(
      'listitem',
    );
    expect(first).toHaveTextContent(`${REPOSITORY}Licence llama3.2, downloaded 1,234,567 times`);
    expect(last).toHaveTextContent('somebody/xNo licence named, downloaded once');
    expect(screen.getByRole('textbox')).toHaveFocus();
  });

  it('says of one that needs an account that it cannot be downloaded here, and does not offer it', async () => {
    renderPage(fakeModelStore({ repositories: [repository({ gated: true })] }));
    await search();
    const entry = within(screen.getByRole('list', { name: 'Found on huggingface.co' })).getByRole('listitem');
    expect(entry).toHaveTextContent('It needs an account at huggingface.co, so it cannot be downloaded here.');
    expect(within(entry).queryByRole('button')).not.toBeInTheDocument();
  });

  it('cannot be begun without words, nor a second time before the answer', async () => {
    const store = fakeModelStore();
    let answer = () => {};
    store.answers['POST /v1/downloads/search'] = () =>
      new Promise((resolve) => {
        answer = () => resolve(downloadRefusal('no-connection', 'There is no connection to huggingface.co.'));
      });
    renderPage(store);
    const field = await screen.findByRole('textbox');
    expect(button('Search')).toBeDisabled();
    fireEvent.change(field, { target: { value: '  ' } });
    fireEvent.submit(field);
    expect(store.bodies).toEqual([]);

    fireEvent.change(field, { target: { value: 'llama' } });
    button('Search').focus();
    fireEvent.click(button('Search'));
    expect(screen.getByText('Asking huggingface.co.')).toBeInTheDocument();
    expect(button('Search')).toHaveAttribute('aria-disabled', 'true');
    fireEvent.submit(field);
    expect(store.bodies).toHaveLength(1);

    answer();
    expect(await screen.findByRole('alert')).toHaveTextContent('There is no connection to huggingface.co.');
    expect(button('Search')).toHaveFocus();
  });

  it.each([
    ['finds nothing', undefined, 'Nothing was found for “llama”. Try fewer words.'],
    ['meets no service', noDownloadService, 'The download service does not answer. Try again in a moment.'],
    [
      'gets no answer',
      () => Promise.reject(new TypeError('Failed to fetch')),
      'huggingface.co could not be asked. Try again in a moment.',
    ],
  ])('says so when it %s', async (_name, answer, words) => {
    const store = fakeModelStore({ repositories: [] });
    if (answer !== undefined) {
      store.answers['POST /v1/downloads/search'] = answer;
    }
    renderPage(store);
    await search();
    expect(screen.getByText(words)).toBeInTheDocument();
    expect(screen.queryByRole('list', { name: 'Found on huggingface.co' })).not.toBeInTheDocument();
  });

  it('brings what has come into sight, but not when the person has gone on to something else', async () => {
    const scroll = vi.spyOn(Element.prototype, 'scrollIntoView');
    renderPage(fakeModelStore());
    await search();
    expect(scroll).toHaveBeenLastCalledWith({ block: 'nearest' });

    scroll.mockClear();
    const field = screen.getByRole('textbox');
    fireEvent.submit(field);
    scroll.mockClear();
    button('Back').focus();
    await waitFor(() => expect(screen.queryByText('Asking huggingface.co.')).not.toBeInTheDocument());
    await second();
    expect(scroll).not.toHaveBeenCalled();
  });
});

describe('the files of a result', () => {
  it('are asked for only by a button, and each says how large it is, and why not when it cannot be had', async () => {
    const store = fakeModelStore({
      there: repositoryFiles({
        files: [
          fileThere(),
          fileThere({ file: 'part-00001-of-00002.gguf', reason: 'one-part', message: 'This is only one part.' }),
        ],
      }),
    });
    renderPage(store);
    const list = await showFiles();
    expect(store.bodies[1]).toEqual({ repository: REPOSITORY });
    expect(screen.getByText('Files: 2')).toHaveAttribute('role', 'status'); // for whoever does not see them come
    const [first, last] = within(list).getAllByRole('listitem');
    expect(first).toHaveTextContent(`${FILE}2.0 GiBIts size is less than half of the 5.2 GiB`);
    expect(last).toHaveTextContent('part-00001-of-00002.gguf2.0 GiBThis is only one part.');
    expect(within(last as HTMLElement).queryByRole('button')).not.toBeInTheDocument();

    fireEvent.click(button(`Hide files of ${REPOSITORY}`));
    expect(list).not.toBeInTheDocument();
    expect(button(`Show files of ${REPOSITORY}`)).toBeInTheDocument();
  });

  it('are not a riddle when there are none, or when nobody says which', async () => {
    const store = fakeModelStore({ there: repositoryFiles({ files: [] }) });
    renderPage(store);
    await search();
    fireEvent.click(button(`Show files of ${REPOSITORY}`));
    expect(screen.getByText('Asking huggingface.co for its files.')).toBeInTheDocument();
    expect(await screen.findByText('There is no file in it that can be used here.')).toBeInTheDocument();

    store.answers['POST /v1/downloads/files'] = () => downloadRefusal('not-found', 'huggingface.co does not have it.');
    fireEvent.click(button(`Hide files of ${REPOSITORY}`));
    fireEvent.click(button(`Show files of ${REPOSITORY}`));
    expect(await screen.findByRole('alert')).toHaveTextContent('huggingface.co does not have it.');
  });

  it('are shown as text and nothing else, like everything that strangers have written', async () => {
    const evil = '<img src=x onerror=alert(1)>';
    const id = `publisher/${evil}`;
    renderPage(
      fakeModelStore({
        repositories: [repository({ id, licence: evil })],
        there: repositoryFiles({ repository: id, licence: evil, files: [fileThere({ file: evil, message: evil })] }),
      }),
    );
    await search();
    fireEvent.click(button(`Show files of ${id}`));
    fireEvent.click(await screen.findByRole('button', { name: `Choose ${evil}` }));
    expect(screen.getByRole('group', { name: `Download ${evil}?` })).toHaveTextContent(`Licence ${evil}. From ${id}`);
    expect(document.querySelector('main img')).toBeNull();
  });
});

describe('the permission', () => {
  it('is one last question with name, size and licence, and can be declined', async () => {
    const store = fakeModelStore();
    renderPage(store);
    const question = await choose();
    expect(question).toHaveFocus();
    expect(question).toHaveTextContent(`2.0 GiB. Licence llama3.2. From ${REPOSITORY} at huggingface.co.`);
    expect(
      within(question)
        .getAllByRole('button')
        .map(({ textContent }) => textContent),
    ).toEqual(['Download', 'Not now']);
    fireEvent.click(button('Not now'));
    expect(button(`Choose ${FILE}`)).toHaveFocus();
    expect(store.asked).not.toContain('POST /v1/downloads');
  });

  it('begins the download of exactly what was shown, and the page follows it', async () => {
    const store = fakeModelStore();
    renderPage(store);
    await choose();
    fireEvent.click(button('Download'));
    const progress = await screen.findByRole('region', { name: `Downloading ${FILE}` });
    expect(store.bodies.at(-1)).toEqual(REQUEST);
    await waitFor(() => expect(progress).toHaveFocus()); // the button that had it is gone
    expect(progress).toHaveTextContent(`Downloading ${FILE}: 1.3 GiB of 2.0 GiB`);
    expect(button(`Choose ${FILE}`)).toBeDisabled(); // one after the other
    expect(questions()).toEqual([]);

    store.download = download({ received_bytes: download().size_bytes, message: 'It is tried again.' });
    await second();
    expect(progress).toHaveTextContent(`Downloading ${FILE}: checking it`);
    expect(progress).toHaveTextContent('It is tried again.');
  });

  it('is asked for one file at a time: another question that was left open has become pointless', async () => {
    const other = 'Llama-3.2-3B-Q8.gguf';
    const store = fakeModelStore({ there: repositoryFiles({ files: [fileThere(), fileThere({ file: other })] }) });
    renderPage(store);
    const question = await choose();
    fireEvent.click(button(`Choose ${other}`));
    expect(questions()).toHaveLength(2);
    fireEvent.click(within(question).getByRole('button', { name: 'Download' }));
    await screen.findByRole('region', { name: `Downloading ${FILE}` });
    expect(questions()).toEqual([]);

    store.download = download({ phase: 'stopped' });
    await second();
    expect(button(`Choose ${other}`)).toBeEnabled();
    expect(questions()).toEqual([]); // and it does not come back by itself
  });

  it('is used up also when all is over by the first look', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/downloads'] = () => {
      store.download = download({ phase: 'received', path: FILE });
      store.models = [model({ file: FILE })];
      return jsonResponse(download(), 202);
    };
    renderPage(store);
    await choose();
    fireEvent.click(button('Download'));
    expect(await screen.findByText(/^Llama 3\.2 3B is here\./)).toBeInTheDocument();
    await waitFor(() => expect(questions()).toEqual([]));
  });

  it('says why the service refuses, in its own words, and leaves the question open', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/downloads'] = () => downloadRefusal('no-room', 'There is not enough room on the disk.');
    renderPage(store);
    const question = await choose();
    button('Download').focus();
    fireEvent.click(button('Download'));
    expect(await within(question).findByRole('alert')).toHaveTextContent('There is not enough room on the disk.');
    expect(button('Download')).toHaveFocus();
    fireEvent.click(button('Not now'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('has nothing to complain about when only the answer got lost', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/downloads'] = () => {
      store.download = download();
      return Promise.reject(new TypeError('Failed to fetch'));
    };
    renderPage(store);
    await choose();
    fireEvent.click(button('Download'));
    expect(await screen.findByRole('region', { name: `Downloading ${FILE}` })).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    store.download = download({ phase: 'stopped' });
    await second();
    expect(questions()).toEqual([]); // the question does not come back by itself
    expect(button(`Choose ${FILE}`)).toBeEnabled();
  });
});

describe('a download', () => {
  it('goes from the progress over the check into the list, and the focus goes with it', async () => {
    const store = fakeModelStore();
    renderPage(store);
    await choose();
    fireEvent.click(button('Download'));
    await screen.findByRole('region', { name: `Downloading ${FILE}` });

    store.download = download({ phase: 'received', path: FILE });
    await second();
    const received = screen.getByText(`${FILE} is downloaded. It is being checked and brought in.`);
    expect(received).toHaveFocus();
    expect(button(`Choose ${FILE}`)).toBeDisabled();

    store.importing = importing({ ...COPYING, file: FILE });
    await second();
    expect(received).not.toBeInTheDocument();
    const copying = screen.getByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    expect(copying).toHaveFocus();

    const said = listen();
    store.importing = importing({ ...COPYING, file: FILE, phase: 'done', compared: true });
    store.models = [model({ file: FILE })];
    await second();
    const end = screen.getByText('Llama 3.2 3B is here. Its checksum is the one that huggingface.co names.');
    expect(end).toHaveFocus();
    expect(screen.queryByText(/the one on the disc/)).not.toBeInTheDocument();
    expect(button('Use Llama 3.2 3B')).toBeEnabled();
    expect(button(`Choose ${FILE}`)).toBeEnabled();
    expect(said.filter((text) => text.includes('It is being checked'))).toEqual([]); // not once more on the way
  });

  it('can still be stopped while the store brings it in, which is said once and not taken back', async () => {
    const store = fakeModelStore({
      download: download({ phase: 'received', path: FILE }),
      importing: importing({ ...COPYING, file: FILE }),
    });
    renderPage(store);
    const copying = await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    const said = listen();
    within(copying).getByRole('button', { name: 'Stop' }).focus();
    fireEvent.click(within(copying).getByRole('button', { name: 'Stop' }));
    const end = await screen.findByText(`Stopped. Nothing of ${FILE} was kept.`);
    await waitFor(() => expect(end).toHaveFocus());
    expect(store.asked).toContain('DELETE /v1/models/import');

    // The backend says "received" until it has looked for the file again, some seconds later, and even after that.
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(screen.getAllByText(/^Stopped\./)).toHaveLength(1);
    expect(said.filter((text) => text.includes('It is being checked'))).toEqual([]);
    expect(end).toHaveFocus();
  });

  it('says once that the model is here, and does not speak of a disc, also when one came from a disc before', async () => {
    const store = fakeModelStore();
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    store.importing = importing({ ...COPYING, phase: 'done' });
    store.models = [model()];
    await second();
    expect(screen.getByText(/^Llama 3\.2 3B is here\. The disc had no checksum/)).toBeInTheDocument();

    await choose();
    fireEvent.click(button('Download'));
    await screen.findByRole('region', { name: `Downloading ${FILE}` });
    store.download = download({ phase: 'received', path: FILE });
    store.importing = importing({ ...COPYING, name: 'Another', file: FILE, phase: 'done', compared: true });
    store.models = [model(), model({ file: FILE, name: 'Another' })];
    await second();
    expect(screen.getAllByText(/ is here\./).map(({ textContent }) => textContent)).toEqual([
      'Another is here. Its checksum is the one that huggingface.co names.',
    ]);
  });

  it('that cannot be brought in says why, and does not pretend to go on', async () => {
    const store = fakeModelStore({ download: download() });
    renderPage(store);
    await screen.findByRole('region', { name: `Downloading ${FILE}` });
    store.download = download({ phase: 'received', path: FILE });
    store.importing = importing({ ...COPYING, file: FILE, phase: 'failed', message: 'The disk is full.' });
    await second();
    expect(screen.getByRole('alert')).toHaveTextContent('Llama 3.2 3B was not brought in. The disk is full.');
    expect(screen.queryByText(/It is being checked/)).not.toBeInTheDocument();
  });

  it('is the next one: what became of a disc before is over, but not of one that is begun meanwhile', async () => {
    const failed = importing({ ...COPYING, phase: 'failed', message: 'The disc is damaged.' });
    const store = fakeModelStore({ download: download(), importing: failed });
    renderPage(store);
    await screen.findByRole('region', { name: `Downloading ${FILE}` });
    expect(screen.queryByText(/was not brought in/)).not.toBeInTheDocument();

    fireEvent.click(await screen.findByRole('button', { name: 'Bring in Llama 3.2 3B' }));
    await screen.findByRole('region', { name: 'Bringing in Llama 3.2 3B' });
    store.importing = failed;
    await second();
    expect(screen.getByRole('alert')).toHaveTextContent('Llama 3.2 3B was not brought in. The disc is damaged.');
  });

  it('can be stopped', async () => {
    const store = fakeModelStore({ download: download() });
    renderPage(store);
    const progress = await screen.findByRole('region', { name: `Downloading ${FILE}` });
    fireEvent.click(within(progress).getByRole('button', { name: 'Stop' }));
    expect(await screen.findByText(`Stopped. Nothing of ${FILE} was kept.`)).toBeInTheDocument();
    expect(store.asked).toContain('DELETE /v1/downloads');
  });

  it('says it when it could not be stopped, and goes on', async () => {
    const store = fakeModelStore({ download: download() });
    store.answers['DELETE /v1/downloads'] = () => new Response('', { status: 502 });
    renderPage(store);
    const progress = await screen.findByRole('region', { name: `Downloading ${FILE}` });
    const stop = within(progress).getByRole('button', { name: 'Stop' });
    stop.focus();
    fireEvent.click(stop);
    expect(await within(progress).findByRole('alert')).toHaveTextContent('Nobody answered. It may go on.');
    expect(stop).toHaveFocus();
  });

  it('that somebody has begun before is shown without taking the focus', async () => {
    renderPage(fakeModelStore({ download: download() }));
    expect(await screen.findByRole('region', { name: `Downloading ${FILE}` })).not.toHaveFocus();
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
  });

  it('is asked about again when nobody says how far it is', async () => {
    const store = fakeModelStore({ download: download() });
    renderPage(store);
    await screen.findByRole('region', { name: `Downloading ${FILE}` });
    store.answers['GET /v1/downloads'] = noDownloadService;
    await second();
    expect(screen.getByRole('alert')).toHaveTextContent('Nobody says how far it is at the moment.');
    expect(screen.getByRole('textbox')).toBeInTheDocument(); // what can be done on the page does not come and go
    delete store.answers['GET /v1/downloads'];
    await second();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});

describe('a download that has failed', () => {
  it('because the connection broke can go on where it stopped', async () => {
    const store = fakeModelStore({ download: broken });
    renderPage(store);
    const end = await screen.findByRole('region', { name: `Download of ${FILE}` });
    expect(end).toHaveTextContent(`${FILE} was not brought in. The connection broke. So far: 1.3 GiB of 2.0 GiB.`);
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
    button('Go on').focus();
    fireEvent.click(button('Go on'));
    const progress = await screen.findByRole('region', { name: `Downloading ${FILE}` });
    await waitFor(() => expect(progress).toHaveFocus());
    expect(store.bodies).toEqual([{ repository: REPOSITORY }, REQUEST]);
  });

  it('says it when it cannot go on either, and when the file is another one by now', async () => {
    const store = fakeModelStore({ download: broken });
    store.answers['POST /v1/downloads/files'] = () =>
      downloadRefusal('no-connection', 'There is no connection to huggingface.co.');
    renderPage(store);
    fireEvent.click(await screen.findByRole('button', { name: 'Go on' }));
    expect(await screen.findByText('There is no connection to huggingface.co.')).toBeInTheDocument();

    delete store.answers['POST /v1/downloads/files'];
    store.there = repositoryFiles({ files: [fileThere({ size_bytes: 7 })] });
    fireEvent.click(button('Go on'));
    expect(await screen.findByText(/^huggingface\.co has another version of this file by now/)).toBeInTheDocument();
    expect(store.asked).not.toContain('POST /v1/downloads');
  });

  it('before anything had come in does not claim that something is here', async () => {
    renderPage(fakeModelStore({ download: { ...broken, received_bytes: 0 } }));
    expect(await screen.findByRole('alert')).toHaveTextContent(/The connection broke\.$/);
    expect(button('Go on')).toBeEnabled();
  });

  it('can be given up, which deletes what has come in', async () => {
    const store = fakeModelStore({ download: broken });
    renderPage(store);
    const giveUp = await screen.findByRole('button', { name: 'Give up' });
    giveUp.focus();
    fireEvent.click(giveUp);
    const end = await screen.findByText(`Stopped. Nothing of ${FILE} was kept.`);
    await waitFor(() => expect(end).toHaveFocus());
    expect(store.asked).toContain('DELETE /v1/downloads');
  });

  it('for another reason only says why, because nothing of it is left', async () => {
    // Whether it did not come in at all or the store did not want it: for the person it is the same.
    renderPage(fakeModelStore({ download: { ...broken, reason: 'checksum', message: 'The file is damaged.' } }));
    expect(await screen.findByRole('alert')).toHaveTextContent(`${FILE} was not brought in. The file is damaged.`);
    expect(screen.queryByRole('button', { name: /Go on|Give up/ })).not.toBeInTheDocument();
  });
});

describe('a download of some other day', () => {
  it.each([
    ['was stopped', { download: download({ phase: 'stopped' }) }],
    ['is in the list', { download: download({ phase: 'received', path: FILE }), models: [model({ file: FILE })] }],
    ['never was', {}],
  ])('is not worth a note when it %s', async (_name, state) => {
    renderPage(fakeModelStore(state));
    await screen.findByRole('list', { name: 'On the disc MODELS' });
    expect(screen.queryByText(/is here\.|Stopped|gguf is downloaded|was not brought in/)).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { level: 2, name: 'Models' })).toHaveFocus();
  });
});
