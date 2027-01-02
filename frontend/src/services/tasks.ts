import type { ApiClient } from './api-client';
import { isCount, isRecord, isText } from './guards';

export interface TaskStep {
  id: string;
  idx: number;
  description: string;
  tool_name: string;
  permission_level: number;
  status: string;
  attempt_count: number;
  verification: Record<string, unknown> | null;
}

export interface TaskSummary {
  id: string;
  objective: string;
  status: string;
  verification_status: string;
  result_summary: string | null;
  error: string | null;
  steps: TaskStep[];
}

export interface ApprovalItem {
  id: string;
  task_id: string | null;
  step_id: string | null;
  tool_name: string;
  effective_level: number;
  tainted: boolean;
  typed_confirmation_required: boolean;
  status: string;
  expires_at: number;
  preview: Record<string, unknown>;
}

function isTaskStep(value: unknown): value is TaskStep {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    isCount(value.idx) &&
    isText(value.description, 500) &&
    isText(value.tool_name, 128) &&
    isCount(value.permission_level) &&
    isText(value.status, 64) &&
    isCount(value.attempt_count) &&
    (value.verification === null || isRecord(value.verification))
  );
}

function isTaskSummary(value: unknown): value is TaskSummary {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    isText(value.objective, 1000) &&
    isText(value.status, 64) &&
    isText(value.verification_status, 64) &&
    (value.result_summary === null || isText(value.result_summary, 2000)) &&
    (value.error === null || isText(value.error, 2000)) &&
    Array.isArray(value.steps) &&
    value.steps.every(isTaskStep)
  );
}

function isApprovalItem(value: unknown): value is ApprovalItem {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    (value.task_id === null || isText(value.task_id, 128)) &&
    (value.step_id === null || isText(value.step_id, 128)) &&
    isText(value.tool_name, 128) &&
    isCount(value.effective_level) &&
    typeof value.tainted === 'boolean' &&
    typeof value.typed_confirmation_required === 'boolean' &&
    isText(value.status, 64) &&
    isCount(value.expires_at) &&
    isRecord(value.preview)
  );
}

export function isTaskList(value: unknown): value is { tasks: TaskSummary[] } {
  return isRecord(value) && Array.isArray(value.tasks) && value.tasks.every(isTaskSummary);
}

export function isApprovalList(value: unknown): value is { approvals: ApprovalItem[] } {
  return isRecord(value) && Array.isArray(value.approvals) && value.approvals.every(isApprovalItem);
}

export function getTasks(client: ApiClient, signal?: AbortSignal): Promise<{ tasks: TaskSummary[] }> {
  return client.get('/v1/tasks', isTaskList, signal === undefined ? {} : { signal });
}

export function getApprovals(client: ApiClient, signal?: AbortSignal): Promise<{ approvals: ApprovalItem[] }> {
  return client.get('/v1/approvals', isApprovalList, signal === undefined ? {} : { signal });
}

export function cancelTask(client: ApiClient, taskId: string): Promise<TaskSummary> {
  return client.post(`/v1/tasks/${encodeURIComponent(taskId)}/cancel`, undefined, isTaskSummary);
}

export function decideApproval(
  client: ApiClient,
  approvalId: string,
  approve: boolean,
  confirmText?: string,
): Promise<ApprovalItem> {
  return client.post(
    `/v1/approvals/${encodeURIComponent(approvalId)}/decide`,
    confirmText === undefined ? { approve } : { approve, confirm_text: confirmText },
    isApprovalItem,
  );
}
