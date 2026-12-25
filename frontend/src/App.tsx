import './App.css';
import { AppHeader } from './components/AppHeader';
import { StartingView } from './components/StartingView';
import { StatusBar } from './components/StatusBar';
import { ConversationView } from './features/conversation/ConversationView';
import { InstallWizard } from './features/install/InstallWizard';
import { NO_MODEL } from './features/model/modelStatus';
import { useBackendHealth } from './hooks/useBackendHealth';
import { useBrowserOnline } from './hooks/useBrowserOnline';
import { useInstaller } from './hooks/useInstaller';
import type { ApiClient } from './services/api-client';

/**
 * Full-screen shell: header, the main surface and a status bar.
 * The main surface is the conversation, except on a live session that can be installed, where it is the install wizard
 * (the backend says which; the page has no other way to reach the wizard, and shows neither before it knows). It only
 * shows what is backed by real data; features that do not exist yet have no controls here.
 */
export function App({ client }: { client: ApiClient }) {
  const backend = useBackendHealth(client);
  const browserOnline = useBrowserOnline();
  const installer = useInstaller(client);

  return (
    <div className="app-shell">
      <AppHeader modelLabel={NO_MODEL.label} modelReason={NO_MODEL.reason} />
      {installer.status === 'checking' && <StartingView />}
      {installer.status === 'unavailable' && <ConversationView model={NO_MODEL} />}
      {installer.status === 'ready' && (
        <InstallWizard
          client={client}
          state={installer.state}
          contact={installer.contact}
          refresh={installer.refresh}
        />
      )}
      <StatusBar backend={backend} browserOnline={browserOnline} />
    </div>
  );
}
