import type { ApiClient } from './api-client';
import { isCount, isRecord, isText } from './guards';

export interface MemoryItem {
  id: string;
  content: string;
  category: string;
  origin: string;
  status: string;
  confidence: number;
  importance: number;
  user_confirmed: boolean;
  superseded_by: string | null;
  created_at: number;
  updated_at: number;
  expires_at: number | null;
}

export interface MemorySettings {
  paused: boolean;
  disabled_categories: string[];
}

function isMemoryItem(value: unknown): value is MemoryItem {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    isText(value.content, 4000) &&
    isText(value.category, 64) &&
    isText(value.origin, 64) &&
    isText(value.status, 64) &&
    typeof value.confidence === 'number' &&
    isCount(value.importance) &&
    typeof value.user_confirmed === 'boolean' &&
    (value.superseded_by === null || isText(value.superseded_by, 128)) &&
    isCount(value.created_at) &&
    isCount(value.updated_at) &&
    (value.expires_at === null || isCount(value.expires_at))
  );
}

export function isMemoryList(value: unknown): value is { memories: MemoryItem[] } {
  return isRecord(value) && Array.isArray(value.memories) && value.memories.every(isMemoryItem);
}

export function isMemorySettings(value: unknown): value is MemorySettings {
  return (
    isRecord(value) &&
    typeof value.paused === 'boolean' &&
    Array.isArray(value.disabled_categories) &&
    value.disabled_categories.every((c) => isText(c, 64))
  );
}

function isDeleted(value: unknown): value is { deleted: boolean } {
  return isRecord(value) && typeof value.deleted === 'boolean';
}

export function isMemoryExport(value: unknown): value is { memories: unknown[] } {
  return isRecord(value) && Array.isArray(value.memories);
}

export function getMemories(client: ApiClient, query = ''): Promise<{ memories: MemoryItem[] }> {
  const path = query.trim() === '' ? '/v1/memories' : `/v1/memories?q=${encodeURIComponent(query.trim())}`;
  return client.get(path, isMemoryList);
}

export function getMemorySettings(client: ApiClient): Promise<MemorySettings> {
  return client.get('/v1/memories/settings', isMemorySettings);
}

export function updateMemorySettings(client: ApiClient, settings: MemorySettings): Promise<MemorySettings> {
  return client.post('/v1/memories/settings', settings, isMemorySettings);
}

export function editMemory(client: ApiClient, id: string, content: string): Promise<MemoryItem> {
  return client.post(`/v1/memories/${encodeURIComponent(id)}/edit`, { content }, isMemoryItem);
}

export function deleteMemory(client: ApiClient, id: string): Promise<{ deleted: boolean }> {
  return client.delete(`/v1/memories/${encodeURIComponent(id)}`, isDeleted);
}

export function exportMemories(client: ApiClient): Promise<{ memories: unknown[] }> {
  return client.get('/v1/memories/export', isMemoryExport);
}
