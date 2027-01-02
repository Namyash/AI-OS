import { useState } from 'react';
import './App.css';
import { AppHeader } from './components/AppHeader';
import { StartingView } from './components/StartingView';
import { StatusBar } from './components/StatusBar';
import { ConversationView } from './features/conversation/ConversationView';
import { EarlierPage } from './features/conversation/EarlierPage';
import { FilesPage } from './features/files/FilesPage';
import { InstallWizard } from './features/install/InstallWizard';
import { LockScreen } from './features/lock/LockScreen';
import { LockSettingsPage } from './features/lock/LockSettingsPage';
import { MemoryPage } from './features/memory/MemoryPage';
import { ModelsPage } from './features/model/ModelsPage';
import { describeModel } from './features/model/modelStatus';
import { SecurityPage } from './features/security/SecurityPage';
import { SettingsPage } from './features/settings/SettingsPage';
import { TasksPage } from './features/tasks/TasksPage';
import { useAssistant } from './hooks/useAssistant';
import { useBackendHealth } from './hooks/useBackendHealth';
import { useBrowserOnline } from './hooks/useBrowserOnline';
import { useConversation } from './hooks/useConversation';
import { useInstaller } from './hooks/useInstaller';
import { useScreenLock } from './hooks/useScreenLock';
import type { ApiClient } from './services/api-client';

/**
 * Full-screen shell: header, the main surface and a status bar.
 * The main surface is the conversation, the earlier ones or the page of the models, except on a live session that can be
 * installed, where it is the install wizard (the backend says which; the page has no other way to reach the wizard, and
 * shows nothing of all this before it knows). It only shows what is backed by real data; features that do not exist yet
 * have no controls here.
 *
 * What the model does and the conversation belong to the shell, so that both go on while the person looks at another page.
 */
export function App({ client }: { client: ApiClient }) {
  const backend = useBackendHealth(client);
  const browserOnline = useBrowserOnline();
  const installer = useInstaller(client);
  const { assistant, refresh, use, stopUsing } = useAssistant(client);
  const conversation = useConversation(client, refresh);
  const screenLock = useScreenLock(client);
  const [surface, setSurface] = useState<
    'conversation' | 'earlier' | 'models' | 'lock' | 'tasks' | 'memory' | 'security' | 'files' | 'settings'
  >('conversation');

  const model = describeModel(assistant);
  const toConversation = () => setSurface('conversation');

  const mainSurface = () => {
    if (screenLock.status?.locked === true) {
      return <LockScreen controls={screenLock} />;
    }
    if (installer.status === 'ready') {
      const { state, contact, refresh: askAgain } = installer;
      return <InstallWizard client={client} state={state} contact={contact} refresh={askAgain} />;
    }
    if (installer.status === 'checking' || assistant === null) {
      return <StartingView />;
    }
    switch (surface) {
      case 'conversation':
        return (
          <ConversationView
            assistant={assistant}
            controls={conversation}
            onOpenModels={() => setSurface('models')}
            onOpenEarlier={() => setSurface('earlier')}
            onOpenTasks={() => setSurface('tasks')}
            onOpenMemory={() => setSurface('memory')}
            onOpenSecurity={() => setSurface('security')}
            onOpenFiles={() => setSurface('files')}
            onOpenSettings={() => setSurface('settings')}
            onOpenLock={() => setSurface('lock')}
            lockEnabled={screenLock.status?.enabled ?? false}
            onLockNow={() => {
              void screenLock.lock();
            }}
          />
        );
      case 'earlier':
        return (
          <EarlierPage
            client={client}
            onOpen={(stored) => {
              conversation.open(stored);
              toConversation();
            }}
            onDeleted={conversation.forget}
            onBack={toConversation}
          />
        );
      case 'models':
        return (
          <ModelsPage
            client={client}
            assistant={assistant}
            onUse={use}
            onStopUsing={stopUsing}
            onBack={toConversation}
          />
        );
      case 'lock':
        return <LockSettingsPage controls={screenLock} onBack={toConversation} />;
      case 'tasks':
        return <TasksPage client={client} onBack={toConversation} />;
      case 'memory':
        return <MemoryPage client={client} onBack={toConversation} />;
      case 'security':
        return <SecurityPage client={client} onBack={toConversation} />;
      case 'files':
        return <FilesPage client={client} onBack={toConversation} />;
      case 'settings':
        return (
          <SettingsPage
            onOpenModels={() => setSurface('models')}
            onOpenMemory={() => setSurface('memory')}
            onOpenSecurity={() => setSurface('security')}
            onOpenLock={() => setSurface('lock')}
            onOpenFiles={() => setSurface('files')}
            onBack={toConversation}
          />
        );
    }
  };

  return (
    <div className="app-shell">
      <AppHeader modelMark={model.mark} modelLabel={model.label} modelReason={model.reason} />
      {mainSurface()}
      <StatusBar backend={backend} browserOnline={browserOnline} />
    </div>
  );
}
