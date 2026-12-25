import { useId, useState } from 'react';
import { StateMark, type StateMarkKind } from '../../components/StateMark';
import type { InstallProgress, StepState } from '../../services/install';
import { StepHeading } from './StepHeading';
import { stepLabel } from './wording';

const MARKS: Readonly<Record<StepState, StateMarkKind>> = {
  pending: 'ring',
  running: 'dashed',
  done: 'solid',
  failed: 'slashed',
};

const STATE_WORDS: Readonly<Record<StepState, string>> = {
  pending: 'waiting',
  running: 'working',
  done: 'done',
  failed: 'failed',
};

/** The steps the installer announced that are finished, and how many it announced. Steps added later (a rollback) are not counted. */
export function countSteps(progress: readonly InstallProgress[]): { done: number; total: number } {
  const planned = progress.filter((step) => step.name !== 'rollback');
  return { done: planned.filter((step) => step.state === 'done').length, total: planned.length };
}

interface ProgressStepProps {
  progress: readonly InstallProgress[];
  contactLost: boolean;
}

/**
 * How many answers of the installer this page has shown: each one brings a new list. The current step's mark moves on with
 * it, so it is a sign of life that stops when the answers do.
 */
function useAnswerCount(progress: readonly InstallProgress[]): number {
  const [shown, setShown] = useState({ progress, count: 0 });
  if (shown.progress !== progress) {
    setShown({ progress, count: shown.count + 1 });
  }
  return shown.count;
}

/** While the installation runs: where it is, from what the installer reports and nothing else. */
export function ProgressStep({ progress, contactLost }: ProgressStepProps) {
  const headingId = useId();
  const turn = useAnswerCount(progress);
  const { done, total } = countSteps(progress);
  const current = progress.find((step) => step.state === 'running');

  return (
    <section aria-labelledby={headingId} className="install-step">
      <StepHeading id={headingId}>Installing</StepHeading>
      <p className="install-step__intro">Do not turn the computer off. This takes a while.</p>

      {total > 0 ? (
        <>
          <progress className="install-progress" max={total} value={done} aria-label="Installation progress" />
          <p className="install-progress__caption" role="status">
            {current === undefined
              ? `${done} of ${total} steps done.`
              : `${stepLabel(current.name)} (step ${done + 1} of ${total})`}
          </p>
        </>
      ) : (
        <p className="install-note" role="status">
          <StateMark kind="dashed" />
          Starting.
        </p>
      )}

      {contactLost && (
        <p className="install-note install-note--attention" role="alert">
          <StateMark kind="slashed" />
          The installer service is not answering. The installation keeps going; this page keeps asking.
        </p>
      )}

      <ol className="install-steps">
        {progress.map((step) => (
          <li key={step.name} data-state={step.state}>
            <StateMark kind={MARKS[step.state]} turn={turn} />
            <span>
              {stepLabel(step.name)}
              <span className="visually-hidden">: {STATE_WORDS[step.state]}</span>
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}
