import { useCallback, useEffect, useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import type { ApiClient } from '../../services/api-client';
import { ApiError } from '../../services/api-error';
import {
  type ApprovalItem,
  cancelTask,
  decideApproval,
  getApprovals,
  getTasks,
  type TaskSummary,
} from '../../services/tasks';
import './tasks.css';

interface TasksPageProps {
  client: ApiClient;
  onBack: () => void;
}

const CONFIRM_WORD = 'CONFIRM';

/** Shows task history, live step states, and pending permission approvals (M3.7). */
export function TasksPage({ client, onBack }: TasksPageProps) {
  const [tasks, setTasks] = useState<TaskSummary[]>([]);
  const [approvals, setApprovals] = useState<ApprovalItem[]>([]);
  const [confirmTexts, setConfirmTexts] = useState<Record<string, string>>({});
  const [error, setError] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [taskList, approvalList] = await Promise.all([getTasks(client), getApprovals(client)]);
      setTasks(taskList.tasks);
      setApprovals(approvalList.approvals);
      setError('');
    } catch {
      setError('Could not load tasks right now.');
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleDecide = async (item: ApprovalItem, approve: boolean) => {
    setBusyId(item.id);
    setError('');
    try {
      await decideApproval(
        client,
        item.id,
        approve,
        item.typed_confirmation_required ? confirmTexts[item.id] : undefined,
      );
      setConfirmTexts((prev) => {
        const next = { ...prev };
        delete next[item.id];
        return next;
      });
      await load();
    } catch (caught) {
      setError(caught instanceof ApiError && caught.detail ? caught.detail : 'Could not record that decision.');
    } finally {
      setBusyId(null);
    }
  };

  const handleCancel = async (taskId: string) => {
    setBusyId(taskId);
    setError('');
    try {
      await cancelTask(client, taskId);
      await load();
    } catch {
      setError('Could not stop that task.');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <PageLayout
      title="Tasks and approvals"
      icon="check"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="tasks-page">
        {error !== '' && (
          <p className="tasks-page__error" role="alert">
            {error}
          </p>
        )}

        <section className="tasks-page__section" aria-label="Pending approvals">
          <h3 className="tasks-page__heading">Pending approvals</h3>
          {approvals.length === 0 ? (
            <p className="tasks-page__empty">No actions are waiting for your permission.</p>
          ) : (
            approvals.map((item) => {
              const summary = typeof item.preview.summary === 'string' ? item.preview.summary : `Run ${item.tool_name}`;
              const confirmValue = confirmTexts[item.id] ?? '';
              const canApprove = !item.typed_confirmation_required || confirmValue.trim() === CONFIRM_WORD;
              return (
                <article key={item.id} className="tasks-card glass">
                  <div className="tasks-card__head">
                    <p className="tasks-card__title">{summary}</p>
                    <span className="tasks-card__badge">
                      Level {item.effective_level}
                      {item.tainted ? ' · untrusted data in context' : ''}
                    </span>
                  </div>
                  <p className="tasks-page__note">Tool: {item.tool_name}</p>
                  {item.typed_confirmation_required && (
                    <label className="tasks-page__note">
                      Type {CONFIRM_WORD} to allow this critical action:{' '}
                      <input
                        className="tasks-card__confirm"
                        type="text"
                        value={confirmValue}
                        onChange={(event) => setConfirmTexts((prev) => ({ ...prev, [item.id]: event.target.value }))}
                        disabled={busyId === item.id}
                      />
                    </label>
                  )}
                  <div className="tasks-card__actions">
                    <button
                      type="button"
                      className="button button--primary button--small"
                      disabled={busyId === item.id || !canApprove}
                      onClick={() => void handleDecide(item, true)}
                    >
                      Approve
                    </button>
                    <button
                      type="button"
                      className="button button--small"
                      disabled={busyId === item.id}
                      onClick={() => void handleDecide(item, false)}
                    >
                      Deny
                    </button>
                  </div>
                </article>
              );
            })
          )}
        </section>

        <section className="tasks-page__section" aria-label="Task history">
          <h3 className="tasks-page__heading">Task history</h3>
          {tasks.length === 0 ? (
            <p className="tasks-page__empty">No tasks have run yet.</p>
          ) : (
            tasks.map((task) => {
              const active =
                task.status === 'pending' ||
                task.status === 'awaiting_approval' ||
                task.status === 'running' ||
                task.status === 'interrupted';
              return (
                <article key={task.id} className="tasks-card glass">
                  <div className="tasks-card__head">
                    <p className="tasks-card__title">{task.objective}</p>
                    <span className="tasks-card__badge">{task.status}</span>
                  </div>
                  {task.steps.length > 0 && (
                    <ol className="tasks-card__steps">
                      {task.steps.map((step) => (
                        <li key={step.id}>
                          {step.description} ({step.tool_name}) — <strong>{step.status}</strong>
                        </li>
                      ))}
                    </ol>
                  )}
                  {task.error !== null && <p className="tasks-page__error">{task.error}</p>}
                  {active && (
                    <div className="tasks-card__actions">
                      <button
                        type="button"
                        className="button button--small"
                        disabled={busyId === task.id}
                        onClick={() => void handleCancel(task.id)}
                      >
                        Stop task
                      </button>
                    </div>
                  )}
                </article>
              );
            })
          )}
        </section>
      </div>
    </PageLayout>
  );
}
