import './AppHeader.css';
import { Orb } from './Orb';
import { StateMark, type StateMarkKind } from './StateMark';

interface AppHeaderProps {
  modelMark: StateMarkKind;
  /** The model's state in a few words, for example "No model loaded", or its name when all is well. */
  modelLabel: string;
  /** What is wrong with it, in plain words; empty when nothing is. */
  modelReason: string;
}

/**
 * The product's name, then the truthful state of the model. Nothing here is interactive. The state is a polite live region,
 * so that a change (a model is ready, or has failed) is announced to screen readers without moving the focus.
 */
export function AppHeader({ modelMark, modelLabel, modelReason }: AppHeaderProps) {
  return (
    <header className="app-header glass glass--capsule">
      <Orb size="mark" />
      <h1 className="app-header__title">Private AI OS</h1>
      <div className="app-header__model" role="status">
        <StateMark kind={modelMark} />
        <span className="app-header__label">{modelLabel}</span>{' '}
        {modelReason !== '' && <span className="app-header__reason">{modelReason}</span>}
      </div>
    </header>
  );
}
