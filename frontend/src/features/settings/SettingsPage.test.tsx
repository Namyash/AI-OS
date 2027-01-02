import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { SettingsPage } from './SettingsPage';

describe('SettingsPage (M6.7)', () => {
  it('links all settings sections and triggers navigation callbacks', () => {
    const callbacks = {
      onOpenModels: vi.fn(),
      onOpenMemory: vi.fn(),
      onOpenSecurity: vi.fn(),
      onOpenLock: vi.fn(),
      onOpenFiles: vi.fn(),
      onBack: vi.fn(),
    };
    render(<SettingsPage {...callbacks} />);

    fireEvent.click(screen.getByRole('button', { name: 'Open models' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open memory' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open security' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open screen lock' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open files' }));
    fireEvent.click(screen.getByRole('button', { name: 'Back to conversation' }));

    expect(callbacks.onOpenModels).toHaveBeenCalledOnce();
    expect(callbacks.onOpenMemory).toHaveBeenCalledOnce();
    expect(callbacks.onOpenSecurity).toHaveBeenCalledOnce();
    expect(callbacks.onOpenLock).toHaveBeenCalledOnce();
    expect(callbacks.onOpenFiles).toHaveBeenCalledOnce();
    expect(callbacks.onBack).toHaveBeenCalledOnce();
  });
});
