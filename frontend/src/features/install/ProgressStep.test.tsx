import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { steps } from '../../test/install-fakes';
import { ProgressStep } from './ProgressStep';

const answer = () => steps(['wipe', 'done', ''], ['copy-system', 'running', ''], ['initramfs', 'pending', '']);

function directions(): (string | null | undefined)[] {
  return screen.getAllByRole('listitem').map((item) => item.querySelector('circle')?.getAttribute('transform'));
}

describe('the mark of the current step', () => {
  it('moves on with each answer of the installer, and only it', () => {
    const { rerender } = render(<ProgressStep progress={answer()} contactLost={false} />);
    const seen = [directions()];
    for (let count = 0; count < 2; count += 1) {
      rerender(<ProgressStep progress={answer()} contactLost={false} />);
      seen.push(directions());
    }

    expect(new Set(seen.map(([, current]) => current)).size).toBe(3);
    expect(seen.every(([done, , pending]) => done === null && pending === null)).toBe(true);
    expect(within(screen.getAllByRole('listitem')[1] as HTMLElement).getByText(/working/)).toBeInTheDocument();
  });

  it('stands still while no answer comes', () => {
    const last = answer();
    const { rerender } = render(<ProgressStep progress={last} contactLost={false} />);
    const before = directions();
    rerender(<ProgressStep progress={last} contactLost={true} />);

    expect(directions()).toEqual(before);
  });
});
