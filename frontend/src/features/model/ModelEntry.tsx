import type { ReactNode, Ref } from 'react';
import { StateMark, type StateMarkKind } from '../../components/StateMark';

/** How it stands with a model: whether it fits, that it is in use, or what is wrong with it. The mark says it without words. */
export interface EntryState {
  mark: StateMarkKind;
  words: string;
}

interface ModelEntryProps {
  ref?: Ref<HTMLLIElement>;
  name: string;
  facts: string;
  state?: EntryState;
  /**
   * Why what was asked for last was not done. It takes the place of the state: there it is beside the button that was
   * pressed, and in sight.
   */
  problem?: string | null;
  /** What can be done with it. */
  children?: ReactNode;
}

/** A line of a list of models: what it is called, the facts about it, how it stands with it, and the buttons for it. */
export function ModelEntry({ ref, name, facts, state, problem = null, children }: ModelEntryProps) {
  return (
    <li ref={ref} className="model">
      <div className="model__about">
        <p className="model__name">{name}</p>
        <p className="model__facts">{facts}</p>
        {problem === null && state !== undefined && (
          <p className="model__state">
            <StateMark kind={state.mark} />
            <span>{state.words}</span>
          </p>
        )}
        {problem !== null && (
          <p className="model__state model__state--problem" role="alert">
            <StateMark kind="slashed" />
            <span>{problem}</span>
          </p>
        )}
      </div>
      {children}
    </li>
  );
}
