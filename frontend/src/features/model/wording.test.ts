import { describe, expect, it } from 'vitest';
import { ApiError } from '../../services/api-error';
import { FileChangedError } from '../../services/downloads';
import { repository } from '../../test/downloads-fakes';
import { COPYING, model, SUM } from '../../test/models-fakes';
import {
  describeEnd,
  describeLicence,
  describeModel,
  describeRefusal,
  describeRepository,
  describeUse,
  fitMark,
  formatDay,
  groupChecksum,
  joinFacts,
  nameAmong,
} from './wording';

describe('the words about models', () => {
  it('show a day and a checksum so that a person can read them', () => {
    expect(formatDay(Date.UTC(2026, 11, 26, 12))).toBe('26 December 2026');
    expect(groupChecksum(SUM)).toBe(Array.from({ length: 16 }, () => 'ab12').join(' '));
  });

  it('name one of several so that nobody can mistake it', () => {
    expect(nameAmong(['Llama', 'Qwen'], 'Llama', 'a.gguf')).toBe('Llama');
    expect(nameAmong(['Llama', 'Qwen', 'Llama'], 'Llama', 'a.gguf')).toBe('Llama (a.gguf)');
  });

  it('break between two facts, and not within one', () => {
    expect(joinFacts('a.gguf', '2.0 GiB', 'here since 26 December 2026')).toBe(
      'a.gguf, 2.0\u00a0GiB, here\u00a0since\u00a026\u00a0December\u00a02026',
    );
  });

  it('say of a model how it did, once it was tried', () => {
    const words = (facts: string) => facts.replaceAll('\u00a0', ' ');
    const facts = 'llama.gguf, 2.0 GiB, here since 26 December 2026';
    expect(words(describeModel(model()))).toBe(facts);
    const tasks = { asked: 5, kept: 4, right: 3 };
    expect(words(describeModel(model({ tasks })))).toBe(`${facts}, understood 3 of 5 test tasks`);
  });

  it('say how it stands with the model in use, and why it cannot be deleted', () => {
    const model = { file: 'a.gguf', name: 'A' };
    expect(describeUse({ state: 'loading', model, message: '' })).toEqual({
      mark: 'dashed',
      words: 'Being loaded. This can take some minutes. To delete it, stop using it first.',
    });
    expect(describeUse({ state: 'loading', model, message: 'It has ended by itself.' }).words).toMatch(
      /^Being loaded\. It has ended by itself\./,
    );
    expect(describeUse({ state: 'ready', model, message: '' })).toMatchObject({ mark: 'solid' });
    expect(describeUse({ state: 'failed', model, message: 'It is damaged.' })).toEqual({
      mark: 'slashed',
      words: 'It is damaged. To delete it, stop using it first.',
    });
    expect(describeUse({ state: 'failed', model, message: '' }).words).toMatch(/^It could not be loaded\./);
  });

  it('say of a repository what its publisher allows and how often it was downloaded', () => {
    const words = (facts: string) => facts.replaceAll('\u00a0', ' ');
    expect(words(describeRepository(repository()))).toBe('Licence llama3.2, downloaded 1,234,567 times');
    expect(words(describeRepository(repository({ licence: null, downloads: 1 })))).toBe(
      'No licence named, downloaded once',
    );
    expect(describeLicence(' ')).toBe('No licence named');
  });

  it('go with a mark that says the same without colour', () => {
    expect([fitMark('fits'), fitMark('tight'), fitMark('too large'), fitMark(null)]).toEqual([
      'solid',
      'solid',
      'barred',
      'slashed',
    ]);
  });

  it('say how bringing a model in has ended', () => {
    expect(describeEnd({ ...COPYING, phase: 'done', compared: true })).toMatch(/is here\. Its checksum matches/);
    expect(describeEnd({ ...COPYING, phase: 'done' })).toMatch(/is here\. The disc had no checksum/);
    expect(describeEnd({ ...COPYING, phase: 'failed', message: 'The disk is full.' })).toBe(
      'Llama 3.2 3B was not brought in. The disk is full.',
    );
    expect(describeEnd({ ...COPYING, phase: 'stopped' })).toBe('Stopped. Nothing of Llama 3.2 3B was kept.');
    expect(describeEnd(COPYING)).toBe('');
  });

  it.each([
    [
      new ApiError('http', 'x', { status: 422, code: 'model_refused', detail: 'The disk is full.' }),
      'The disk is full.',
    ],
    [new ApiError('http', 'x', { status: 409, code: 'model_store_busy' }), /Another model is being brought in/],
    [new ApiError('http', 'x', { status: 409, code: 'assistant_busy' }), /An answer is being written/],
    [new ApiError('http', 'x', { status: 409, code: 'download_busy' }), /Another model is being downloaded/],
    [new ApiError('http', 'x', { status: 502, code: 'download_unavailable' }), /The download service does not answer/],
    [new ApiError('unauthorized', 'x', { status: 401, code: 'unauthorized' }), /no valid session/],
    [new FileChangedError('x'), /another version of this file by now/],
    [new ApiError('http', 'x', { status: 502, code: 'model_store_unavailable' }), 'Nobody answered.'],
    [new ApiError('http', 'x', { status: 500, code: 'constructor' }), 'Nobody answered.'],
    [new ApiError('timeout', 'x'), 'Nobody answered.'],
    [new TypeError('x'), 'Nobody answered.'],
  ])('say why something was not done: %s', (error, words) => {
    expect(describeRefusal(error, 'Nobody answered.')).toMatch(words);
  });
});
