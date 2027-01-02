import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { App } from '../../App';
import type { FetchLike } from '../../services/api-client';
import { READY } from '../../test/assistant-fakes';
import { HEALTH_BODY, jsonResponse, makeClient } from '../../test/fakes';

describe('Screen lock (M2.8)', () => {
  it('hides the workspace when locked and unlocks with the right PIN', async () => {
    let locked = true;
    const fetch = vi.fn<FetchLike>(async (input, init) => {
      const path = new URL(input).pathname;
      if (path === '/health') {
        return jsonResponse(HEALTH_BODY);
      }
      if (path === '/v1/install/state') {
        return jsonResponse({ available: false });
      }
      if (path === '/v1/assistant') {
        return jsonResponse(READY);
      }
      if (path === '/v1/lock') {
        return jsonResponse({ enabled: true, locked, idle_minutes: 15, retry_after_seconds: 0 });
      }
      if (path === '/v1/lock/unlock') {
        const body = JSON.parse(String(init.body)) as { pin: string };
        if (body.pin === '2580') {
          locked = false;
          return jsonResponse({ enabled: true, locked: false, idle_minutes: 15, retry_after_seconds: 0 });
        }
        return jsonResponse(
          {
            error: { code: 'lock_refused', message: 'Refused', reason: 'wrong-pin', detail: 'That PIN is not right.' },
          },
          422,
        );
      }
      return jsonResponse({ error: { code: 'screen_locked', message: 'The screen is locked' } }, 423);
    });

    render(<App client={makeClient(fetch)} />);

    expect(await screen.findByRole('main', { name: 'Screen locked' })).toBeInTheDocument();
    expect(screen.queryByRole('main', { name: 'Conversation' })).not.toBeInTheDocument();

    const pinInput = screen.getByLabelText('PIN');
    fireEvent.change(pinInput, { target: { value: '0000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('That PIN is not right.');

    fireEvent.change(pinInput, { target: { value: '2580' } });
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }));
    expect(await screen.findByRole('main', { name: 'Conversation' })).toBeInTheDocument();
  });
});
