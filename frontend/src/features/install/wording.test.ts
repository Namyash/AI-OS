import { describe, expect, it } from 'vitest';
import { ApiError } from '../../services/api-error';
import { describeStartFailure, diskTitle, formatSize, refusalText, stepLabel } from './wording';

describe('stepLabel', () => {
  it('says a known step in words', () => {
    expect(stepLabel('luks-format')).toBe('Setting up encryption');
    expect(stepLabel('copy-system')).toBe('Copying the system');
  });

  it('renders a step the table does not know as readable words, so a new installer step needs no change here', () => {
    expect(stepLabel('seal-the-vault')).toBe('Seal the vault');
    expect(stepLabel('a_b-c')).toBe('A b c');
  });

  it('is not fooled by names every object has', () => {
    expect(stepLabel('constructor')).toBe('Constructor');
    expect(refusalText('constructor', 'a reason')).toBe('a reason');
  });

  it('never returns an empty label', () => {
    expect(stepLabel('')).toBe('Working');
    expect(stepLabel('---')).toBe('Working');
  });
});

describe('refusalText', () => {
  it('uses the sentence for a reason it knows', () => {
    expect(refusalText('live-medium', 'sdb backs the live medium')).toBe('This is the disk the system started from.');
  });

  it("falls back to the installer's own line for a reason it does not know, and to a plain sentence without one", () => {
    expect(refusalText('brand-new-reason', 'it is full of surprises')).toBe('it is full of surprises');
    expect(refusalText(null, null)).toBe('The installer refused this.');
    expect(refusalText('brand-new-reason', null)).toBe('The installer refused this.');
  });

  it("adds what was wrong with typed details, minus the installer's prefix", () => {
    expect(refusalText('invalid-input', 'invalid plan: hostname is required')).toBe(
      'The details were not accepted. hostname is required',
    );
    expect(refusalText('invalid-input', null)).toBe('The details were not accepted.');
  });
});

describe('formatSize', () => {
  it.each([
    [64 * 1024 ** 3, '64.0 GiB'],
    [1.5 * 1024 ** 3, '1.5 GiB'],
    [512 * 1024 ** 2, '512 MiB'],
    [1, '1 MiB'],
  ])('%d bytes is %s', (bytes, text) => {
    expect(formatSize(bytes)).toBe(text);
  });
});

describe('describeStartFailure', () => {
  const refused = (reason: string | null, status = 422) =>
    new ApiError('http', 'HTTP 422', { status, code: 'install_refused', ...(reason === null ? {} : { reason }) });

  it('says to choose the disk again when the disk is the problem', () => {
    for (const reason of [
      'live-medium',
      'mounted',
      'too-small',
      'size-changed',
      'not-found',
      'confirmation-mismatch',
    ]) {
      expect(describeStartFailure(refused(reason)).chooseDiskAgain, reason).toBe(true);
    }
  });

  it('does not send the user back to the disk when the typed details are the problem', () => {
    expect(describeStartFailure(refused('invalid-input')).chooseDiskAgain).toBe(false);
    expect(describeStartFailure(refused('unavailable')).chooseDiskAgain).toBe(false);
  });

  it('does not offer to choose again for a reason it does not know', () => {
    expect(describeStartFailure(refused('brand-new-reason'))).toMatchObject({ chooseDiskAgain: false });
    expect(describeStartFailure(refused(null)).chooseDiskAgain).toBe(false);
  });

  it('explains an installation that is already running, a missing session, no answer, and a bug', () => {
    const wrongPhase = new ApiError('http', 'HTTP 409', { status: 409, code: 'install_wrong_phase' });
    expect(describeStartFailure(wrongPhase).text).toMatch(/already started/);
    expect(describeStartFailure(new ApiError('unauthorized', 'no session', { status: 401 })).text).toMatch(
      /no valid session/,
    );
    expect(describeStartFailure(new ApiError('timeout', 'slow')).text).toMatch(/did not answer/);
    expect(describeStartFailure(new ApiError('network', 'down')).text).toMatch(/did not answer/);
    expect(describeStartFailure(new TypeError('boom')).text).toMatch(/Nothing was started/);
    const helperSilent = new ApiError('http', 'HTTP 502', { status: 502, code: 'install_helper_unavailable' });
    expect(describeStartFailure(helperSilent).text).toMatch(/did not answer/);
    const other = new ApiError('http', 'HTTP 403', { status: 403, code: 'forbidden_origin' });
    expect(describeStartFailure(other).text).toMatch(/could not start/);
  });

  it('knows which failures leave it open whether the installation has begun', () => {
    const open = [
      new ApiError('timeout', 'slow'),
      new ApiError('network', 'down'),
      new ApiError('invalid-response', 'garbled', { status: 202 }),
      new ApiError('http', 'HTTP 502', { status: 502, code: 'install_helper_unavailable' }),
      new ApiError('http', 'HTTP 500', { status: 500 }),
    ];
    const settled = [
      refused('mounted'),
      new ApiError('http', 'HTTP 409', { status: 409, code: 'install_wrong_phase' }),
      new ApiError('http', 'HTTP 422', { status: 422, code: 'validation_error' }),
      new ApiError('http', 'no status'),
      new ApiError('unauthorized', 'no session', { status: 401 }),
      new TypeError('boom'),
    ];

    expect(open.map((error) => describeStartFailure(error).mayHaveStarted)).toEqual(open.map(() => true));
    expect(settled.map((error) => describeStartFailure(error).mayHaveStarted)).toEqual(settled.map(() => false));
  });
});

describe('diskTitle', () => {
  it('is the hardware name when there is one and a plain word when there is none, never the disk name again', () => {
    expect(diskTitle('Virtual disk')).toBe('Virtual disk');
    expect(diskTitle('')).toBe('Disk');
  });
});
