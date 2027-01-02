import { type FormEvent, useCallback, useEffect, useState } from 'react';
import { PageLayout } from '../../components/PageLayout';
import type { ApiClient } from '../../services/api-client';
import { ApiError } from '../../services/api-error';
import {
  deleteMemory,
  editMemory,
  exportMemories,
  getMemories,
  getMemorySettings,
  type MemoryItem,
  type MemorySettings,
  updateMemorySettings,
} from '../../services/memory';
import './memory.css';

interface MemoryPageProps {
  client: ApiClient;
  onBack: () => void;
}

const CATEGORIES = ['preference', 'project', 'interest', 'decision', 'instruction', 'workflow', 'knowledge', 'fact'];

/** Browse, search, edit, delete, export, and pause personal memories (M4.7). */
export function MemoryPage({ client, onBack }: MemoryPageProps) {
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [settings, setSettings] = useState<MemorySettings>({ paused: false, disabled_categories: [] });
  const [query, setQuery] = useState('');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const load = useCallback(
    async (searchText: string) => {
      try {
        const [list, cfg] = await Promise.all([getMemories(client, searchText), getMemorySettings(client)]);
        setMemories(list.memories);
        setSettings(cfg);
        setError('');
      } catch {
        setError('Could not load memories.');
      }
    },
    [client],
  );

  useEffect(() => {
    void load('');
  }, [load]);

  const handleSearch = (event: FormEvent) => {
    event.preventDefault();
    void load(query);
  };

  const handleTogglePaused = async () => {
    try {
      const next = await updateMemorySettings(client, {
        ...settings,
        paused: !settings.paused,
      });
      setSettings(next);
      setNotice(next.paused ? 'Remembering paused.' : 'Remembering resumed.');
    } catch {
      setError('Could not update memory settings.');
    }
  };

  const handleToggleCategory = async (category: string) => {
    const disabled = settings.disabled_categories.includes(category)
      ? settings.disabled_categories.filter((c) => c !== category)
      : [...settings.disabled_categories, category];
    try {
      const next = await updateMemorySettings(client, { ...settings, disabled_categories: disabled });
      setSettings(next);
    } catch {
      setError('Could not update category settings.');
    }
  };

  const handleSaveEdit = async (id: string) => {
    try {
      await editMemory(client, id, editDraft);
      setEditingId(null);
      setEditDraft('');
      await load(query);
      setNotice('Memory updated.');
    } catch (caught) {
      setError(caught instanceof ApiError && caught.detail ? caught.detail : 'Could not update memory.');
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await deleteMemory(client, id);
      await load(query);
      setNotice('Memory deleted.');
    } catch {
      setError('Could not delete memory.');
    }
  };

  const handleExport = async () => {
    try {
      const exported = await exportMemories(client);
      const blob = new Blob([JSON.stringify(exported, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'private-ai-memories.json';
      link.click();
      URL.revokeObjectURL(url);
      setNotice(`Exported ${exported.memories.length} memory item(s).`);
    } catch {
      setError('Could not export memories.');
    }
  };

  return (
    <PageLayout
      title="Memory"
      icon="person"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="memory-page">
        <form className="memory-page__controls" onSubmit={handleSearch}>
          <input
            className="memory-page__input"
            type="search"
            aria-label="Search memories"
            placeholder="Search memories..."
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          <button type="submit" className="button button--small">
            Search
          </button>
          <button type="button" className="button button--small" onClick={() => void handleTogglePaused()}>
            {settings.paused ? 'Resume remembering' : 'Pause remembering'}
          </button>
          <button type="button" className="button button--small" onClick={() => void handleExport()}>
            Export
          </button>
        </form>

        <fieldset className="memory-page__categories" aria-label="Memory categories">
          {CATEGORIES.map((category) => (
            <label key={category} className="memory-page__category">
              <input
                type="checkbox"
                checked={!settings.disabled_categories.includes(category)}
                onChange={() => void handleToggleCategory(category)}
              />
              {category}
            </label>
          ))}
        </fieldset>

        {error !== '' && (
          <p className="memory-page__error" role="alert">
            {error}
          </p>
        )}
        {notice !== '' && (
          <p className="memory-card__meta" role="status">
            {notice}
          </p>
        )}

        <div className="memory-page__list">
          {memories.length === 0 ? (
            <p className="memory-page__empty">No memories stored.</p>
          ) : (
            memories.map((item) => (
              <article key={item.id} className="memory-card glass">
                <p className="memory-card__meta">
                  {item.category} · {item.status} · {item.origin}
                </p>
                {editingId === item.id ? (
                  <>
                    <input
                      className="memory-page__input"
                      type="text"
                      aria-label="Edit memory"
                      value={editDraft}
                      onChange={(event) => setEditDraft(event.target.value)}
                    />
                    <div className="memory-card__actions">
                      <button
                        type="button"
                        className="button button--primary button--small"
                        onClick={() => void handleSaveEdit(item.id)}
                      >
                        Save
                      </button>
                      <button type="button" className="button button--small" onClick={() => setEditingId(null)}>
                        Cancel
                      </button>
                    </div>
                  </>
                ) : (
                  <>
                    <p className="memory-card__content">{item.content}</p>
                    <div className="memory-card__actions">
                      <button
                        type="button"
                        className="button button--small"
                        onClick={() => {
                          setEditingId(item.id);
                          setEditDraft(item.content);
                        }}
                      >
                        Edit
                      </button>
                      <button type="button" className="button button--small" onClick={() => void handleDelete(item.id)}>
                        Delete
                      </button>
                    </div>
                  </>
                )}
              </article>
            ))
          )}
        </div>
      </div>
    </PageLayout>
  );
}
