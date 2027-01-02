import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { FetchLike } from '../../services/api-client';
import { jsonResponse, makeClient } from '../../test/fakes';
import { TasksPage } from './TasksPage';

describe('TasksPage (M3.7)', () => {
  it('requires typing CONFIRM for level 4 approvals and shows task history', async () => {
    const decided: Array<Record<string, unknown>> = [];
    const fetch = vi.fn<FetchLike>(async (input, init) => {
      const path = new URL(input).pathname;
      if (path === '/v1/tasks') {
        return jsonResponse({
          tasks: [
            {
              id: 't1',
              objective: 'Empty trash',
              status: 'awaiting_approval',
              verification_status: 'unverified',
              result_summary: null,
              error: null,
              steps: [
                {
                  id: 's1',
                  idx: 0,
                  description: 'Empty trash',
                  tool_name: 'fs.trash_empty',
                  permission_level: 4,
                  status: 'awaiting_approval',
                  attempt_count: 0,
                  verification: null,
                },
              ],
            },
          ],
        });
      }
      if (path === '/v1/approvals') {
        return jsonResponse({
          approvals: [
            {
              id: 'a1',
              task_id: 't1',
              step_id: 's1',
              tool_name: 'fs.trash_empty',
              effective_level: 4,
              tainted: true,
              typed_confirmation_required: true,
              status: 'pending',
              expires_at: Date.now() + 60_000,
              preview: { summary: 'Permanently delete 2 items from the trash' },
            },
          ],
        });
      }
      if (path === '/v1/approvals/a1/decide') {
        decided.push(JSON.parse(String(init.body)) as Record<string, unknown>);
        return jsonResponse({
          id: 'a1',
          task_id: 't1',
          step_id: 's1',
          tool_name: 'fs.trash_empty',
          effective_level: 4,
          tainted: true,
          typed_confirmation_required: true,
          status: 'approved',
          expires_at: Date.now() + 60_000,
          preview: { summary: 'Permanently delete 2 items from the trash' },
        });
      }
      return jsonResponse({});
    });

    render(<TasksPage client={makeClient(fetch)} onBack={() => {}} />);

    expect(await screen.findByText('Permanently delete 2 items from the trash')).toBeInTheDocument();
    const approve = screen.getByRole('button', { name: 'Approve' });
    expect(approve).toBeDisabled();

    const confirmInput = screen.getByRole('textbox');
    fireEvent.change(confirmInput, { target: { value: 'CONFIRM' } });
    expect(approve).toBeEnabled();

    fireEvent.click(approve);
    expect(decided).toEqual([{ approve: true, confirm_text: 'CONFIRM' }]);
  });
});
