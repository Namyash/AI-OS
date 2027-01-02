import { useCallback, useEffect, useState } from 'react';
import { formatSize } from '../../components/formatSize';
import { PageLayout } from '../../components/PageLayout';
import type { ApiClient } from '../../services/api-client';
import {
  type FilePreview,
  listWorkspaceFiles,
  previewWorkspaceFile,
  type WorkspaceListing,
} from '../../services/files';
import './files.css';

interface FilesPageProps {
  client: ApiClient;
  onBack: () => void;
}

/** Browse allowed workspace folders and preview text files (M6.7). */
export function FilesPage({ client, onBack }: FilesPageProps) {
  const [listing, setListing] = useState<WorkspaceListing | null>(null);
  const [preview, setPreview] = useState<FilePreview | null>(null);
  const [error, setError] = useState('');

  const openDir = useCallback(
    async (path: string) => {
      try {
        const next = await listWorkspaceFiles(client, path);
        setListing(next);
        setPreview(null);
        setError('');
      } catch {
        setError('Could not read that folder.');
      }
    },
    [client],
  );

  useEffect(() => {
    void openDir('.');
  }, [openDir]);

  const openPreview = async (path: string) => {
    try {
      setPreview(await previewWorkspaceFile(client, path));
      setError('');
    } catch {
      setError('Could not preview that file.');
    }
  };

  return (
    <PageLayout
      title="Files"
      icon="disk"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="hub-page">
        {error !== '' && (
          <p className="hub-card__note" role="alert">
            {error}
          </p>
        )}

        {listing !== null && (
          <>
            <div className="hub-card glass">
              <span className="hub-card__note">Folder: {listing.current}</span>
              {listing.parent !== null && (
                <button
                  type="button"
                  className="button button--small"
                  onClick={() => void openDir(listing.parent ?? '.')}
                >
                  Up one folder
                </button>
              )}
            </div>

            {listing.entries.length === 0 ? (
              <p className="hub-card__note">This folder is empty.</p>
            ) : (
              listing.entries.map((entry) => (
                <div key={entry.path} className="hub-card glass">
                  <div>
                    <p className="hub-card__title">{entry.name}</p>
                    <p className="hub-card__note">{entry.kind === 'dir' ? 'Folder' : formatSize(entry.size_bytes)}</p>
                  </div>
                  <button
                    type="button"
                    className="button button--small"
                    onClick={() => (entry.kind === 'dir' ? void openDir(entry.path) : void openPreview(entry.path))}
                  >
                    {entry.kind === 'dir' ? 'Open folder' : 'Preview'}
                  </button>
                </div>
              ))
            )}
          </>
        )}

        {preview !== null && (
          <section aria-label={`Preview of ${preview.name}`}>
            <p className="hub-card__title">
              {preview.name}
              {preview.truncated ? ' (truncated)' : ''}
            </p>
            <pre className="hub-preview">{preview.content}</pre>
          </section>
        )}
      </div>
    </PageLayout>
  );
}
