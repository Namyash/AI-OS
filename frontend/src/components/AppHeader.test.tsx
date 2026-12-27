import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AppHeader } from './AppHeader';

describe('the header', () => {
  it('says how the model is, and changes it in the same place, so that a screen reader hears of it', () => {
    const { rerender } = render(<AppHeader modelMark="dashed" modelLabel="Loading Toy model" modelReason="" />);
    const state = within(screen.getByRole('banner')).getByRole('status');
    expect(state.textContent?.trim()).toBe('Loading Toy model');
    expect(state.querySelector('.state-mark--dashed')).toBeInTheDocument();
    // A header without a reason stays a capsule: its style asks whether there is one.
    expect(state.querySelector('.app-header__reason')).not.toBeInTheDocument();

    rerender(<AppHeader modelMark="slashed" modelLabel="Model failed" modelReason="It has ended by itself." />);
    expect(screen.getByRole('status')).toBe(state);
    expect(state).toHaveTextContent('Model failed It has ended by itself.');
  });

  it('has nothing in it that can be pressed', () => {
    render(<AppHeader modelMark="ring" modelLabel="No model loaded" modelReason="" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
