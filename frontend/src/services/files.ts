import type { ApiClient } from './api-client';
import { isCount, isRecord, isText } from './guards';

export interface WorkspaceEntry {
  name: string;
  path: string;
  kind: string;
  size_bytes: number;
}

export interface WorkspaceListing {
  root: string;
  current: string;
  parent: string | null;
  entries: WorkspaceEntry[];
}

export interface FilePreview {
  path: string;
  name: string;
  content: string;
  truncated: boolean;
}

function isWorkspaceEntry(value: unknown): value is WorkspaceEntry {
  return (
    isRecord(value) &&
    isText(value.name, 255) &&
    isText(value.path, 1024) &&
    isText(value.kind, 16) &&
    isCount(value.size_bytes)
  );
}

export function isWorkspaceListing(value: unknown): value is WorkspaceListing {
  return (
    isRecord(value) &&
    isText(value.root, 1024) &&
    isText(value.current, 1024) &&
    (value.parent === null || isText(value.parent, 1024)) &&
    Array.isArray(value.entries) &&
    value.entries.every(isWorkspaceEntry)
  );
}

export function isFilePreview(value: unknown): value is FilePreview {
  return (
    isRecord(value) &&
    isText(value.path, 1024) &&
    isText(value.name, 255) &&
    isText(value.content, 65536) &&
    typeof value.truncated === 'boolean'
  );
}

export function listWorkspaceFiles(client: ApiClient, path = '.'): Promise<WorkspaceListing> {
  return client.get(`/v1/files?path=${encodeURIComponent(path)}`, isWorkspaceListing);
}

export function previewWorkspaceFile(client: ApiClient, path: string): Promise<FilePreview> {
  return client.get(`/v1/files/preview?path=${encodeURIComponent(path)}`, isFilePreview);
}
