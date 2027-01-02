import { afterEach, describe, expect, it, vi } from 'vitest';
import { hangingFetch, makeClient } from '../test/fakes';
import { COPYING, disc, fakeModelStore, model, modelOnDisc, storeRefusal } from '../test/models-fakes';
import { HELPER_TIMEOUT_MS } from './api-client';
import { deleteModel, fetchDiscs, fetchModels, isDiscs, isModels, startImport, stopImport } from './models';

describe('the replies about models are checked, not trusted', () => {
  it('accepts a complete list, also when the store does not answer', () => {
    const broken = model({ context_length: null, sha256: null, fit: null });
    const tried = model({ tasks: { asked: 5, kept: 5, right: 0 } });
    expect(isModels({ models: [model(), broken, tried], importing: COPYING })).toBe(true);
    expect(isModels({ models: [], importing: null })).toBe(true);
  });

  it.each([
    ['no list', { models: null, importing: null }],
    ['nothing about the import', { models: [] }],
    ['a model without a name', { models: [{ ...model(), name: undefined }], importing: null }],
    ['a size that is not a whole number', { models: [model({ size_bytes: 1.5 })], importing: null }],
    [
      'nothing about how long a conversation may be',
      { models: [{ ...model(), context_length: undefined }], importing: null },
    ],
    ['a name that is far too long', { models: [model({ name: 'x'.repeat(3_000) })], importing: null }],
    ['an unknown word for whether it fits', { models: [{ ...model(), fit: 'perhaps' }], importing: null }],
    ['nothing about how it did', { models: [{ ...model(), tasks: undefined }], importing: null }],
    ['half of how it did', { models: [{ ...model(), tasks: { asked: 5, right: 4 } }], importing: null }],
    ['an unknown phase', { models: [], importing: { ...COPYING, phase: 'melting' } }],
    ['more models than there can be', { models: Array.from({ length: 1_001 }, () => model()), importing: null }],
  ])('rejects %s', (_name, reply) => {
    expect(isModels(reply)).toBe(false);
  });

  it('accepts discs with and without something to show', () => {
    const empty = disc({ label: '', reason: 'no-disc', message: 'There is no disc in this drive.', models: [] });
    expect(isDiscs({ discs: [disc(), empty] })).toBe(true);
    expect(isDiscs({ discs: [] })).toBe(true);
  });

  it.each([
    ['no list', {}],
    ['a disc without a drive', { discs: [{ ...disc(), drive: 7 }] }],
    ['a model on it without a message', { discs: [disc({ models: [{ ...modelOnDisc(), message: null as never }] })] }],
    ['a count that is none', { discs: [disc({ more: -1 })] }],
  ])('rejects %s', (_name, reply) => {
    expect(isDiscs(reply)).toBe(false);
  });
});

describe('what the page asks for', () => {
  it('uses the routes of the backend, and says exactly which file is meant', async () => {
    const store = fakeModelStore({ models: [model({ file: 'a b.gguf' })] });
    const client = makeClient(store.fetch);

    expect((await fetchModels(client)).models).toHaveLength(1);
    expect(await fetchDiscs(client)).toEqual([disc()]);
    expect(await startImport(client, 'sr1', modelOnDisc({ path: 'folder/x.gguf', size_bytes: 7 }))).toEqual(COPYING);
    expect((await stopImport(client)).phase).toBe('stopped');
    await deleteModel(client, 'a b.gguf');

    expect(store.models).toEqual([]);
    expect(store.asked).toEqual([
      'GET /v1/models',
      'GET /v1/models/discs',
      'POST /v1/models/import',
      'DELETE /v1/models/import',
      'DELETE /v1/models/a%20b.gguf',
    ]);
    expect(store.bodies).toEqual([{ drive: 'sr1', path: 'folder/x.gguf', size_bytes: 7 }]);
  });

  it('hands on why the store refuses something', async () => {
    const store = fakeModelStore();
    store.answers['POST /v1/models/import'] = () => storeRefusal('no-room', 'There is not enough room on the disk.');
    await expect(startImport(makeClient(store.fetch), 'sr0', modelOnDisc())).rejects.toMatchObject({
      code: 'model_refused',
      reason: 'no-room',
      detail: 'There is not enough room on the disk.',
    });
  });
});

describe('how long the page waits', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it.each([
    ['the list', fetchModels],
    ['the discs', fetchDiscs],
    ['the start', (client: ReturnType<typeof makeClient>) => startImport(client, 'sr0', modelOnDisc())],
    ['the stop', stopImport],
    ['deleting', (client: ReturnType<typeof makeClient>) => deleteModel(client, 'a.gguf')],
  ])('for %s: longer than the backend waits for the store', async (_name, ask) => {
    vi.useFakeTimers();
    const settled = vi.fn();
    const asking = ask(makeClient(hangingFetch)).catch(settled);
    await vi.advanceTimersByTimeAsync(HELPER_TIMEOUT_MS - 1);
    expect(settled).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await asking;
    expect(settled).toHaveBeenCalledWith(expect.objectContaining({ kind: 'timeout' }));
  });
});
