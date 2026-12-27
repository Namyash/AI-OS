import type { ButtonHTMLAttributes, Ref } from 'react';

interface ActionButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'type' | 'className' | 'onClick'> {
  ref?: Ref<HTMLButtonElement>;
  look?: 'primary' | 'danger';
  /** It was pressed, and the answer is not in yet. */
  busy?: boolean;
  onPress: () => void;
}

/**
 * A button of a list whose action the backend has to answer. Until it has, the button does nothing more, but it keeps the
 * focus: a button that is `disabled` loses it, and then the focus is nowhere.
 *
 * The second press of a double click does not count. By then the button can have become its own opposite, or another one can
 * stand in its place.
 */
export function ActionButton({ look, busy = false, onPress, ...rest }: ActionButtonProps) {
  return (
    <button
      type="button"
      className={`button button--small${look === undefined ? '' : ` button--${look}`}`}
      aria-disabled={busy}
      onClick={(event) => {
        if (!busy && event.detail < 2) {
          onPress();
        }
      }}
      {...rest}
    />
  );
}
