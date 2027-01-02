import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../../services/api-client';
import { jsonResponse, makeClient } from '../../test/fakes';
import { MemoryPage } from './MemoryPage';

describe('MemoryPage (M4.7)', () => {
  it('lists, pauses, and deletes memories', async () => {
    let items = [
      {
        id: 'm1',
        content: 'Prefers concise answers.',
        category: 'preference',
        origin: 'user_stated',
        status: 'active',
        confidence: 1,
        importance: 3,
        user_confirmed: true,
        superseded_by: null,
        created_at: 1000,
        updated_at: 1000,
        expires_at: null,
      },
    ];
    let paused = false;

    const fetch = vi.fn<FetchLike>(async (input, init) => {
      const path = new URL(input).pathname;
      const method = init.method ?? 'GET';
      if (path === '/v1/memories' && method === 'GET') {
        return jsonResponse({ memories: items });
      }
      if (path === '/v1/memories/settings' && method === 'GET') {
        return jsonResponse({ paused, disabled_categories: [] });
      }
      if (path === '/v1/memories/settings' && method === 'POST') {
        paused = (JSON.parse(String(init.body)) as { paused: boolean }).paused;
        return jsonResponse({ paused, disabled_categories: [] });
      }
      if (path === '/v1/memories/m1' && method === 'DELETE') {
        items = [];
        return jsonResponse({ deleted: true });
      }
      return jsonResponse({});
    });

    render(<MemoryPage client={makeClient(fetch)} onBack={() => {}} />);
    expect(await screen.findByText('Prefers concise answers.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Pause remembering' }));
    expect(await screen.findByRole('button', { name: 'Resume remembering' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    expect(await screen.findByText('No memories stored.')).toBeInTheDocument();
  });
});
