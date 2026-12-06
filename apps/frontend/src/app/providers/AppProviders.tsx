import { ChakraProvider } from '@chakra-ui/react';
import { useState, type ReactNode } from 'react';
import { Provider as ReduxProvider } from 'react-redux';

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
        <ChakraProvider theme={theme} colorModeManager={themeStorageManager} toastOptions={TOAST_OPTIONS}>
          {children}
        </ChakraProvider>
      </I18nProvider>
    </ReduxProvider>
  );
}
