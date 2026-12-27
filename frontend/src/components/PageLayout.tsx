import { type FormEvent, type ReactNode, useId } from 'react';
import { useFocusWhenShown } from '../hooks/useFocusWhenShown';
import { Icon, type IconName } from './Icon';
import './PageLayout.css';
import { ScrollArea } from './ScrollArea';

/** Which of several questions a page is. Pages that are none have no number. */
export interface PagePosition {
  number: number;
  of: number;
}

interface PageLayoutProps {
  title: string;
  icon: IconName;
  position?: PagePosition;
  /** Something about an earlier attempt, above the page's own content. */
  notice?: ReactNode;
  /** The buttons, on a line that stays in sight while the content scrolls. The most likely one comes first. */
  actions?: ReactNode;
  /** Makes the page a form: Enter in a field does what the first button does. */
  onSubmit?: () => void;
  children: ReactNode;
}

/**
 * The frame of a page: where one is, what the page is about, its content, and its buttons.
 *
 * A page appearing is a page change as far as a keyboard or screen-reader user is concerned, so its heading takes the
 * focus (and is read out together with which question it is), and the first Tab from there reaches the first control.
 */
export function PageLayout({ title, icon, position, notice, actions, onSubmit, children }: PageLayoutProps) {
  const headingId = useId();
  const positionId = useId();
  const heading = useFocusWhenShown<HTMLHeadingElement>({ preventScroll: true }); // a notice above it is read first

  const page = (
    <>
      <ScrollArea>
        <div className="page__content">
          {position !== undefined && <Position id={positionId} {...position} />}
          {notice}
          <div className="page__head">
            <span className="page__icon">
              <Icon name={icon} />
            </span>
            <h2
              id={headingId}
              ref={heading}
              className="page__title"
              tabIndex={-1}
              aria-describedby={position === undefined ? undefined : positionId}
            >
              {title}
            </h2>
          </div>
          {children}
        </div>
      </ScrollArea>
      {actions !== undefined && <div className="page__actions">{actions}</div>}
    </>
  );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit?.();
  };

  return (
    <section aria-labelledby={headingId} className="page">
      {onSubmit === undefined ? (
        page
      ) : (
        <form onSubmit={submit} className="page__form">
          {page}
        </form>
      )}
    </section>
  );
}

function Position({ id, number, of }: PagePosition & { id: string }) {
  return (
    <p className="page__position">
      <span id={id} className="visually-hidden">
        Step {number} of {of}
      </span>
      {Array.from({ length: of }, (_, index) => index + 1).map((step) => (
        <span key={step} className="page__pip" data-reached={step <= number} aria-hidden="true" />
      ))}
    </p>
  );
}
