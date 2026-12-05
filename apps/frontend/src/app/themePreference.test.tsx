import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { ThemeSegmented, ThemeTiles } from '../shared/components/ThemeSwitcher';
import { renderWithProviders } from '../test/utils';
import { readThemePreference, themeStorageManager } from './themePreference';

describe('theme preference', () => {
  it('follows the system until the user chooses', () => {
    expect(readThemePreference()).toBe('system');
    expect(themeStorageManager.get()).toBeUndefined();
  });

  it('ignores an unknown stored value', () => {
    window.localStorage.setItem('plummy.theme', 'purple');
    expect(readThemePreference()).toBe('system');
  });

  it('saves the choice and keeps "system" as a choice of its own', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ThemeSegmented />);
    const group = screen.getByRole('radiogroup', { name: 'Theme' });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole('radio', { name: 'System' })).toHaveAttribute('aria-checked', 'true');

    await user.click(screen.getByRole('radio', { name: 'Dark' }));
    expect(window.localStorage.getItem('plummy.theme')).toBe('dark');
    expect(themeStorageManager.get()).toBe('dark');
    expect(screen.getByRole('radio', { name: 'Dark' })).toHaveAttribute('aria-checked', 'true');

    await user.click(screen.getByRole('radio', { name: 'System' }));
    expect(window.localStorage.getItem('plummy.theme')).toBe('system');
    expect(themeStorageManager.get()).toBeUndefined();
  });

  it('offers the same choice as tiles on the account page', async () => {
    const user = userEvent.setup();
    renderWithProviders(<ThemeTiles />);
    expect(screen.getAllByRole('radio')).toHaveLength(3);
    await user.click(screen.getByRole('radio', { name: 'Light' }));
    expect(screen.getByRole('radio', { name: 'Light' })).toHaveAttribute('aria-checked', 'true');
    expect(window.localStorage.getItem('plummy.theme')).toBe('light');
  });
});
