import type { ApiClient } from './api-client';
import { isCount, isRecord, isText } from './guards';

export interface SecurityEventItem {
  id: number;
  ts: number;
  user_id: string | null;
  category: string;
  severity: string;
  actor: string;
  action: string;
  subject: string | null;
  details: Record<string, unknown>;
  prev_hash: string;
  event_hash: string;
}

export interface ChainStatus {
  ok: boolean;
  count: number;
  broken_id: number | null;
  reason: string;
}

export interface PermissionRuleItem {
  id: string;
  user_id: string;
  capability: string;
  scope: string;
  max_level: number;
  mode: string;
  created_at: number;
  expires_at: number | null;
}

export interface SecretMetaItem {
  name: string;
  updated_at: number;
}

export interface NetworkRuleItem {
  id: string;
  account: string;
  host: string;
  duration: string;
  created_at: number;
  used: boolean;
}

function isSecurityEvent(value: unknown): value is SecurityEventItem {
  return (
    isRecord(value) &&
    isCount(value.id) &&
    isCount(value.ts) &&
    (value.user_id === null || isText(value.user_id, 128)) &&
    isText(value.category, 64) &&
    isText(value.severity, 32) &&
    isText(value.actor, 64) &&
    isText(value.action, 64) &&
    (value.subject === null || isText(value.subject, 256)) &&
    isRecord(value.details) &&
    isText(value.prev_hash, 64) &&
    isText(value.event_hash, 64)
  );
}

function isChainStatus(value: unknown): value is ChainStatus {
  return (
    isRecord(value) &&
    typeof value.ok === 'boolean' &&
    isCount(value.count) &&
    (value.broken_id === null || isCount(value.broken_id)) &&
    isText(value.reason, 200)
  );
}

export function isSecurityEventsReply(value: unknown): value is { chain: ChainStatus; events: SecurityEventItem[] } {
  return (
    isRecord(value) && isChainStatus(value.chain) && Array.isArray(value.events) && value.events.every(isSecurityEvent)
  );
}

function isPermissionRule(value: unknown): value is PermissionRuleItem {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    isText(value.user_id, 128) &&
    isText(value.capability, 64) &&
    isText(value.scope, 1024) &&
    isCount(value.max_level) &&
    isText(value.mode, 16) &&
    isCount(value.created_at) &&
    (value.expires_at === null || isCount(value.expires_at))
  );
}

export function isPermissionList(value: unknown): value is { rules: PermissionRuleItem[] } {
  return isRecord(value) && Array.isArray(value.rules) && value.rules.every(isPermissionRule);
}

function isSecretMeta(value: unknown): value is SecretMetaItem {
  return isRecord(value) && isText(value.name, 64) && isCount(value.updated_at);
}

export function isSecretList(value: unknown): value is { secrets: SecretMetaItem[] } {
  return isRecord(value) && Array.isArray(value.secrets) && value.secrets.every(isSecretMeta);
}

function isNetworkRule(value: unknown): value is NetworkRuleItem {
  return (
    isRecord(value) &&
    isText(value.id, 128) &&
    isText(value.account, 64) &&
    isText(value.host, 255) &&
    isText(value.duration, 16) &&
    isCount(value.created_at) &&
    typeof value.used === 'boolean'
  );
}

export function isNetworkRuleList(value: unknown): value is { rules: NetworkRuleItem[] } {
  return isRecord(value) && Array.isArray(value.rules) && value.rules.every(isNetworkRule);
}

function isFlag(value: unknown): value is Record<string, boolean> {
  return isRecord(value);
}

export function getSecurityEvents(client: ApiClient) {
  return client.get('/v1/security/events', isSecurityEventsReply);
}

export function exportSecurityEvents(client: ApiClient) {
  return client.get('/v1/security/events/export', isSecurityEventsReply);
}

export function getPermissionRules(client: ApiClient) {
  return client.get('/v1/security/permissions', isPermissionList);
}

export function revokePermissionRule(client: ApiClient, ruleId: string) {
  return client.delete(`/v1/security/permissions/${encodeURIComponent(ruleId)}`, isFlag);
}

export function getSecrets(client: ApiClient) {
  return client.get('/v1/secrets', isSecretList);
}

export function setSecret(client: ApiClient, name: string, value: string) {
  return client.post('/v1/secrets', { name, value }, isSecretMeta);
}

export function deleteSecret(client: ApiClient, name: string) {
  return client.delete(`/v1/secrets/${encodeURIComponent(name)}`, isFlag);
}

export function getNetworkRules(client: ApiClient) {
  return client.get('/v1/network/rules', isNetworkRuleList);
}

export function allowNetworkRule(client: ApiClient, account: string, host: string, duration: string) {
  return client.post('/v1/network/rules', { account, host, duration }, isNetworkRule);
}

export function revokeNetworkRule(client: ApiClient, ruleId: string) {
  return client.delete(`/v1/network/rules/${encodeURIComponent(ruleId)}`, isFlag);
}
