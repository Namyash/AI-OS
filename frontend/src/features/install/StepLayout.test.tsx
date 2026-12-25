import { createEvent, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { StepLayout } from './StepLayout';

describe('the frame of a wizard page', () => {
  it('is named by its title alone: its picture and its marks are not read out', () => {
    const { container } = render(
      <StepLayout title="A question" icon="disk" position={{ number: 2, of: 4 }}>
        <p>What it is about</p>
      </StepLayout>,
    );

    expect(screen.getByRole('region', { name: 'A question' })).toBeInTheDocument();
    expect(screen.queryByRole('img')).not.toBeInTheDocument();
    const marks = [...container.querySelectorAll('.step__pip')];
    expect(marks.map((mark) => mark.getAttribute('data-reached'))).toEqual(['true', 'true', 'false', 'false']);
    expect(marks.every((mark) => mark.getAttribute('aria-hidden') === 'true')).toBe(true);
    expect(screen.getByRole('heading', { name: 'A question' })).toHaveAccessibleDescription('Step 2 of 4');
  });

  it('keeps its buttons outside the part that scrolls, so that they are always in sight', () => {
    const { container } = render(
      <StepLayout title="A question" icon="disk" actions={<button type="button">Continue</button>}>
        <p>A very long list</p>
      </StepLayout>,
    );

    const scrolling = container.querySelector('.sheet__scroll');
    expect(scrolling).toContainElement(screen.getByText('A very long list'));
    expect(scrolling).not.toContainElement(screen.getByRole('button', { name: 'Continue' }));
  });

  it('has no empty line of buttons when there is nothing to press', () => {
    const { container } = render(
      <StepLayout title="Working" icon="install">
        <p>Wait</p>
      </StepLayout>,
    );

    expect(screen.getByRole('heading', { name: 'Working' })).not.toHaveAttribute('aria-describedby');
    expect(container.querySelector('.step__actions')).toBeNull();
    expect(container.querySelector('.sheet__scroll')).toBe(container.querySelector('.step')?.lastElementChild);
  });

  it('gives its heading the focus without scrolling what stands above it out of sight', () => {
    const focus = vi.spyOn(HTMLElement.prototype, 'focus');
    render(
      <StepLayout title="A question" icon="disk" notice={<p role="alert">The last attempt failed.</p>}>
        <p>What it is about</p>
      </StepLayout>,
    );

    expect(screen.getByRole('heading', { name: 'A question' })).toHaveFocus();
    expect(focus.mock.calls).toEqual([[{ preventScroll: true }]]);
    expect(screen.getByRole('alert').compareDocumentPosition(screen.getByRole('heading'))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it('as a form, answers Enter itself: the browser must not load the page again, which would lose what was typed', () => {
    const onSubmit = vi.fn();
    render(
      <StepLayout title="A question" icon="person" onSubmit={onSubmit} actions={<button type="submit">Go</button>}>
        <input aria-label="Name" />
      </StepLayout>,
    );

    const form = screen.getByLabelText('Name').closest('form') as HTMLFormElement;
    expect(form).toContainElement(screen.getByRole('button', { name: 'Go' }));
    const submit = createEvent.submit(form);
    fireEvent(form, submit);

    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(submit.defaultPrevented).toBe(true);
  });
});
