import type { RefObject } from 'react';
import { Orb } from '../../components/Orb';
import type { TalkingStatus } from '../model/modelStatus';

interface EmptyStateProps {
  heading: RefObject<HTMLHeadingElement | null>;
  talking: TalkingStatus;
  onOpenModels: () => void;
}

/**
 * Shown while there are no messages: what comes next. It says only what is true of this build. Wording that promises a
 * guarantee (approvals, where data lives, what runs where) belongs here only once the feature exists and a test exercises it
 * (THREAT_MODEL section 3, PHASE1_PLAN definition of done).
 */
export function EmptyState({ heading, talking, onOpenModels }: EmptyStateProps) {
  return (
    <section className="empty-state" aria-labelledby="empty-state-heading">
      <Orb size="full" />
      <h2 id="empty-state-heading" ref={heading} className="empty-state__heading" tabIndex={-1}>
        {talking.heading}
      </h2>
      <p className="empty-state__intro">{talking.introduction}</p>
      {talking.needsModel && (
        <button type="button" className="button button--primary empty-state__action" onClick={onOpenModels}>
          Models
        </button>
      )}
    </section>
  );
}
