import { describe, expect, it } from 'vitest';
import { FAILED, LOADING, NONE, READY, UNAVAILABLE } from '../../test/assistant-fakes';
import { describeModel, describeTalking } from './modelStatus';

describe('what the header says about the model', () => {
  it.each([
    [null, 'Looking for the model', ''],
    [NONE, 'No model loaded', ''],
    [LOADING, 'Loading Toy model', ''],
    [{ ...LOADING, message: 'It is being loaded again.' }, 'Loading Toy model', 'It is being loaded again.'],
    [READY, 'Toy model', ''],
    [FAILED, 'Model failed', 'There was not enough memory for it.'],
    [UNAVAILABLE, 'No model loaded', 'The engine does not answer.'],
    [
      { ...UNAVAILABLE, message: '' },
      'No model loaded',
      'The part of the system that runs the models does not answer.',
    ],
  ])('%j', (assistant, label, reason) => {
    expect(describeModel(assistant)).toMatchObject({ label, reason });
  });

  it('has a mark of its own shape for whether one is there, is coming, is missing or has failed', () => {
    const marks = [READY, LOADING, NONE, FAILED].map((assistant) => describeModel(assistant).mark);
    expect(marks).toEqual(['solid', 'dashed', 'ring', 'slashed']);
  });
});

describe('what the page says while there is no message', () => {
  it.each([
    [NONE, 'Choose a model to begin', true],
    [LOADING, 'Loading Toy model', false],
    [READY, 'Talk to Toy model', false],
    [FAILED, 'Choose a model to begin', true],
    [UNAVAILABLE, 'Choose a model to begin', true],
  ])('%j', (assistant, heading, needsModel) => {
    expect(describeTalking(assistant)).toMatchObject({ heading, needsModel });
  });

  it('says why the last model is not there', () => {
    expect(describeTalking(FAILED).introduction).toContain(
      'Toy model is not running. There was not enough memory for it.',
    );
    expect(describeTalking(UNAVAILABLE).introduction).toContain('The engine does not answer. This page keeps asking.');
  });

  it('says how to write a message before the first one', () => {
    expect(describeTalking(READY).introduction).toMatch(/press Enter.*Shift\+Enter begins a new line/);
  });

  it('sees nothing in the way only when the model is ready', () => {
    const free = [NONE, LOADING, READY, FAILED, UNAVAILABLE].filter((one) => describeTalking(one).obstacle === '');
    expect(free).toEqual([READY]);
  });
});
