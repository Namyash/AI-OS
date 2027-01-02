import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../../services/api-client';
import { jsonResponse, makeClient } from '../../test/fakes';
import { SecurityPage } from './SecurityPage';

describe('SecurityPage (M5.2, M5.3, M5.5)', () => {
  it('shows verified chain, secret names only, and network rule controls', async () => {
    let secrets = [{ name: 'github_token', updated_at: 1000 }];
    let netRules = [
      { id: 'n1', account: 'pai-download', host: 'huggingface.co', duration: 'once', created_at: 1000, used: false },
    ];
    const fetch = vi.fn<FetchLike>(async (input, init) => {
      const path = new URL(input).pathname;
      const method = init.method ?? 'GET';
      if (path === '/v1/security/events') {
        return jsonResponse({
          chain: { ok: true, count: 2, broken_id: null, reason: '' },
          events: [
            {
              id: 2,
              ts: 2000,
              user_id: null,
              category: 'network',
              severity: 'notice',
              actor: 'user',
              action: 'allow',
              subject: 'pai-download:huggingface.co',
              details: {},
              prev_hash: '0'.repeat(64),
              event_hash: 'a'.repeat(64),
            },
          ],
        });
      }
      if (path === '/v1/security/permissions') {
        return jsonResponse({ rules: [] });
      }
      if (path === '/v1/secrets' && method === 'GET') {
        return jsonResponse({ secrets });
      }
      if (path === '/v1/secrets/github_token' && method === 'DELETE') {
        secrets = [];
        return jsonResponse({ deleted: true });
      }
      if (path === '/v1/network/rules' && method === 'GET') {
        return jsonResponse({ rules: netRules });
      }
      if (path === '/v1/network/rules/n1' && method === 'DELETE') {
        netRules = [];
        return jsonResponse({ revoked: true });
      }
      return jsonResponse({});
    });

    render(<SecurityPage client={makeClient(fetch)} onBack={() => {}} />);

    expect(await screen.findByText('Chain verified (2)')).toBeInTheDocument();
    expect(screen.getByText('github_token')).toBeInTheDocument();
    expect(screen.getByText('pai-download → huggingface.co (once)')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Delete secret' }));
    expect(await screen.findByText('No secrets stored.')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Revoke network' }));
    expect(await screen.findByText('All outbound connections are blocked.')).toBeInTheDocument();
  });
});
