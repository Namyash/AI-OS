import { PageLayout } from '../../components/PageLayout';
import '../files/files.css';

interface SettingsPageProps {
  onOpenModels: () => void;
  onOpenMemory: () => void;
  onOpenSecurity: () => void;
  onOpenLock: () => void;
  onOpenFiles: () => void;
  onBack: () => void;
}

/** One place for all Private AI OS settings: models, memory, security, screen lock, and files (M6.7). */
export function SettingsPage({
  onOpenModels,
  onOpenMemory,
  onOpenSecurity,
  onOpenLock,
  onOpenFiles,
  onBack,
}: SettingsPageProps) {
  const entries = [
    {
      title: 'Models',
      note: 'Bring in, download, test, or switch local AI models.',
      open: onOpenModels,
      label: 'Open models',
    },
    {
      title: 'Memory',
      note: 'Search, edit, delete, export, or pause what the AI remembers.',
      open: onOpenMemory,
      label: 'Open memory',
    },
    {
      title: 'Security',
      note: 'Audit log chain, secrets vault, network rules, and permissions.',
      open: onOpenSecurity,
      label: 'Open security',
    },
    {
      title: 'Screen lock',
      note: 'Set or change your PIN and auto-lock timeout.',
      open: onOpenLock,
      label: 'Open screen lock',
    },
    {
      title: 'Files',
      note: 'Browse your allowed workspace folders and preview files.',
      open: onOpenFiles,
      label: 'Open files',
    },
  ];

  return (
    <PageLayout
      title="Settings"
      icon="check"
      actions={
        <button type="button" className="button" onClick={onBack}>
          Back to conversation
        </button>
      }
    >
      <div className="hub-page">
        {entries.map((entry) => (
          <div key={entry.title} className="hub-card glass">
            <div>
              <p className="hub-card__title">{entry.title}</p>
              <p className="hub-card__note">{entry.note}</p>
            </div>
            <button type="button" className="button button--small" onClick={entry.open}>
              {entry.label}
            </button>
          </div>
        ))}
      </div>
    </PageLayout>
  );
}
