import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import type { ApiClient } from '../../services/api-client';
import { ApiError } from '../../services/api-error';
import {
  allowNetworkRule,
  type ChainStatus,
  deleteSecret,
  exportSecurityEvents,
  getNetworkRules,
  getPermissionRules,
  getSecrets,
  getSecurityEvents,
  type NetworkRuleItem,
  type PermissionRuleItem,
  revokeNetworkRule,
  revokePermissionRule,
  type SecretMetaItem,
  type SecurityEventItem,
  setSecret,
} from '../../services/security';
import './security.css';

interface SecurityPageProps {
  client: ApiClient;
  onBack: () => void;
}

const NETWORK_ACCOUNTS = ['pai-download', 'pai-privd', 'pai-browser', 'pai-backend'] as const;

/** Unified Security page: audit log & chain check (M5.5), secrets vault (M5.2), network controls (M5.3). */
export function SecurityPage({ client, onBack }: SecurityPageProps) {
  const [chain, setChain] = useState<ChainStatus | null>(null);
  const [events, setEvents] = useState<SecurityEventItem[]>([]);
  const [permissions, setPermissions] = useState<PermissionRuleItem[]>([]);
  const [secrets, setSecrets] = useState<SecretMetaItem[]>([]);
  const [networkRules, setNetworkRules] = useState<NetworkRuleItem[]>([]);
  const [secretName, setSecretName] = useState('');
  const [secretValue, setSecretValue] = useState('');
  const [netAccount, setNetAccount] = useState<string>('pai-download');
  const [netHost, setNetHost] = useState('');
  const [netDuration, setNetDuration] = useState('once');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const [ev, perms, sec, net] = await Promise.all([
        getSecurityEvents(client),
        getPermissionRules(client),
        getSecrets(client),
        getNetworkRules(client),
      ]);
      setChain(ev.chain);
      setEvents(ev.events);
      setPermissions(perms.rules);
      setSecrets(sec.secrets);
      setNetworkRules(net.rules);
      setError('');
    } catch {
      setError('Could not load security state.');
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSaveSecret = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    try {
      await setSecret(client, secretName, secretValue);
      setSecretName('');
      setSecretValue('');
      await load();
      setNotice('Secret saved in the encrypted vault.');
    } catch (caught) {
      setError(caught instanceof ApiError && caught.detail ? caught.detail : 'Could not save secret.');
    }
  };

  const handleAddNetwork = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setNotice('');
    try {
      await allowNetworkRule(client, netAccount, netHost, netDuration);
      setNetHost('');
      await load();
      setNotice('Network rule added.');
    } catch (caught) {
      setError(caught instanceof ApiError && caught.detail ? caught.detail : 'Could not add network rule.');
    }
  };

  const handleExport = async () => {
    try {
      const exported = await exportSecurityEvents(client);
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'security-events.json';
      link.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported ${exported.events.length} security event(s).`);
    } catch {
      setError('Could not export security events.');
    }
  };

  return (
    <PageLayout
      title="Security"
      icon="lock"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="security-page">
        {error !== '' && (
          <p className="security-error" role="alert">
            {error}
          </p>
        )}
        {notice !== '' && (
          <p className="security-note" role="status">
            {notice}
          </p>
        )}

        <section className="security-section" aria-label="Security audit log">
          <div className="security-section__head">
            <h3 className="security-section__title">Audit log</h3>
            <div className="security-row">
              {chain !== null && (
                <span className="security-badge">
                  {chain.ok ? `Chain verified (${chain.count})` : `Chain broken at #${chain.broken_id}`}
                </span>
              )}
              <button type="button" className="button button--small" onClick={() => void handleExport()}>
                Export log
              </button>
            </div>
          </div>
          {events.length === 0 ? (
            <p className="security-note">No security events recorded yet.</p>
          ) : (
            events.slice(0, 25).map((ev) => (
              <div key={ev.id} className="security-card glass">
                <span>
                  #{ev.id} · <strong>{ev.category}</strong> / {ev.action} ({ev.actor})
                  {ev.subject ? ` — ${ev.subject}` : ''}
                </span>
                <span className="security-badge">{ev.severity}</span>
              </div>
            ))
          )}
        </section>

        <section className="security-section" aria-label="Secrets vault">
          <h3 className="security-section__title">Secrets vault</h3>
          <p className="security-note">The AI sees only secret names. Values are encrypted and never displayed.</p>
          <form className="security-row" onSubmit={(event) => void handleSaveSecret(event)}>
            <input
              className="security-input"
              type="text"
              aria-label="Secret name"
              placeholder="name (e.g. github_token)"
              value={secretName}
              onChange={(event) => setSecretName(event.target.value)}
            />
            <input
              className="security-input"
              type="password"
              aria-label="Secret value"
              autoComplete="off"
              placeholder="secret value"
              value={secretValue}
              onChange={(event) => setSecretValue(event.target.value)}
            />
            <button type="submit" className="button button--primary button--small">
              Save secret
            </button>
          </form>
          {secrets.length === 0 ? (
            <p className="security-note">No secrets stored.</p>
          ) : (
            secrets.map((sec) => (
              <div key={sec.name} className="security-card glass">
                <span>{sec.name}</span>
                <button
                  type="button"
                  className="button button--small"
                  onClick={() => {
                    void deleteSecret(client, sec.name).then(() => load());
                  }}
                >
                  Delete secret
                </button>
              </div>
            ))
          )}
        </section>

        <section className="security-section" aria-label="Network controls">
          <h3 className="security-section__title">Network controls</h3>
          <p className="security-note">Default-deny. The local AI engine (pai-llm) can never access the network.</p>
          <form className="security-row" onSubmit={(event) => void handleAddNetwork(event)}>
            <select
              className="security-input"
              aria-label="Service account"
              value={netAccount}
              onChange={(event) => setNetAccount(event.target.value)}
            >
              {NETWORK_ACCOUNTS.map((acc) => (
                <option key={acc} value={acc}>
                  {acc}
                </option>
              ))}
            </select>
            <input
              className="security-input"
              type="text"
              aria-label="Allowed host"
              placeholder="huggingface.co"
              value={netHost}
              onChange={(event) => setNetHost(event.target.value)}
            />
            <select
              className="security-input"
              aria-label="Duration"
              value={netDuration}
              onChange={(event) => setNetDuration(event.target.value)}
            >
              <option value="once">once</option>
              <option value="session">session</option>
              <option value="always">always</option>
            </select>
            <button type="submit" className="button button--primary button--small">
              Allow host
            </button>
          </form>
          {networkRules.length === 0 ? (
            <p className="security-note">All outbound connections are blocked.</p>
          ) : (
            networkRules.map((rule) => (
              <div key={rule.id} className="security-card glass">
                <span>
                  {rule.account} → {rule.host} ({rule.duration}
                  {rule.used ? ', used' : ''})
                </span>
                <button
                  type="button"
                  className="button button--small"
                  onClick={() => {
                    void revokeNetworkRule(client, rule.id).then(() => load());
                  }}
                >
                  Revoke network
                </button>
              </div>
            ))
          )}
        </section>

        <section className="security-section" aria-label="Permission rules">
          <h3 className="security-section__title">Permission rules</h3>
          {permissions.length === 0 ? (
            <p className="security-note">No persistent permission rules granted.</p>
          ) : (
            permissions.map((rule) => (
              <div key={rule.id} className="security-card glass">
                <span>
                  {rule.capability} · {rule.scope} (level {rule.max_level}, {rule.mode})
                </span>
                <button
                  type="button"
                  className="button button--small"
                  onClick={() => {
                    void revokePermissionRule(client, rule.id).then(() => load());
                  }}
                >
                  Revoke rule
                </button>
              </div>
            ))
          )}
        </section>
      </div>
    </PageLayout>
  );
}
