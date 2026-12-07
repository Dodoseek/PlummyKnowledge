import { ChakraProvider, extendTheme } from '@chakra-ui/react';
import { useMemo, useState, type ReactNode } from 'react';
import { Provider as ReduxProvider } from 'react-redux';

import { useI18n } from '../../i18n/context';
import { I18nProvider } from '../../i18n/I18nProvider';
import { makeStore, type AppStore } from '../store/store';
import { theme } from '../theme';
import { TOAST_OPTIONS } from '../toastOptions';
import { themeStorageManager } from '../themePreference';

interface AppProvidersProps {
  children: ReactNode;
  /** Injected in tests; the app creates its own store once. */
  store?: AppStore;
}

export function AppProviders({ children, store }: AppProvidersProps) {
  const [appStore] = useState(() => store ?? makeStore());
  return (
    <ReduxProvider store={appStore}>
      <I18nProvider>
        <ThemedProvider>{children}</ThemedProvider>
      </I18nProvider>
    </ReduxProvider>
  );
}

/** Chakra with the direction of the active language: drawers, menus and logical props follow it (ADR-029). */
function ThemedProvider({ children }: { children: ReactNode }) {
  const { dir } = useI18n();
  const directed = useMemo(
    () => (dir === theme.direction ? theme : extendTheme({ direction: dir }, theme)),
    [dir],
  );
  return (
    <ChakraProvider theme={directed} colorModeManager={themeStorageManager} toastOptions={TOAST_OPTIONS}>
      {children}
    </ChakraProvider>
  );
}
