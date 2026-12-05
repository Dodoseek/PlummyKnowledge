import { createLocalStorageManager, useColorMode } from '@chakra-ui/react';
import { useCallback, useEffect, useState } from 'react';

/** Light, dark or the operating system's choice. Only a display preference: kept in this browser. */
export type ThemePreference = 'light' | 'dark' | 'system';

export const THEME_PREFERENCES: readonly ThemePreference[] = ['light', 'dark', 'system'];

const KEY = 'plummy.theme';

function isPreference(value: unknown): value is ThemePreference {
  return value === 'light' || value === 'dark' || value === 'system';
}

export function readThemePreference(): ThemePreference {
  try {
    const value = window.localStorage.getItem(KEY);
    return isPreference(value) ? value : 'system';
  } catch {
    return 'system';
  }
}

function writeThemePreference(value: ThemePreference): void {
  try {
    window.localStorage.setItem(KEY, value);
  } catch {
    // Private mode or blocked storage: the choice lasts until the page reloads.
  }
}

/**
 * Chakra's color mode store: it starts from the saved choice and never writes on its own (Chakra would save the
 * resolved "light"/"dark" and lose "system"). `useThemePreference` saves the choice.
 */
export const themeStorageManager: ReturnType<typeof createLocalStorageManager> = {
  type: 'localStorage',
  ssr: false,
  get: () => {
    const value = readThemePreference();
    return value === 'system' ? undefined : value;
  },
  set: () => undefined,
};

const subscribers = new Set<(value: ThemePreference) => void>();

/** The theme choice, shared by every switcher on the page, and its setter. */
export function useThemePreference(): [ThemePreference, (value: ThemePreference) => void] {
  const { setColorMode } = useColorMode();
  const [preference, setPreferenceState] = useState<ThemePreference>(readThemePreference);

  useEffect(() => {
    subscribers.add(setPreferenceState);
    return () => {
      subscribers.delete(setPreferenceState);
    };
  }, []);

  // "System" follows the operating system while the page is open.
  useEffect(() => {
    if (preference !== 'system' || typeof window.matchMedia !== 'function') return undefined;
    const query = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => {
      setColorMode('system');
    };
    query.addEventListener('change', onChange);
    return () => {
      query.removeEventListener('change', onChange);
    };
  }, [preference, setColorMode]);

  const setPreference = useCallback(
    (value: ThemePreference) => {
      writeThemePreference(value);
      setColorMode(value);
      for (const subscriber of subscribers) subscriber(value);
    },
    [setColorMode],
  );

  return [preference, setPreference];
}
