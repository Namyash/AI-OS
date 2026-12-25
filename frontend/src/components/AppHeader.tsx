import './AppHeader.css';
import { Orb } from './Orb';
import { StateMark } from './StateMark';

interface AppHeaderProps {
  /** Short model state, for example "No model loaded". */
  modelLabel: string;
  /** Why the model is in that state, in plain words. */
  modelReason: string;
}

/** The product's name, then the truthful state of the model. Nothing here is interactive. */
export function AppHeader({ modelLabel, modelReason }: AppHeaderProps) {
  return (
    <header className="app-header glass glass--capsule">
      <Orb size="mark" />
      <h1 className="app-header__title">Private AI OS</h1>
      <p className="app-header__state">
        <StateMark kind="ring" />
        {modelLabel}
      </p>
      <p className="app-header__reason">{modelReason}</p>
    </header>
  );
}
