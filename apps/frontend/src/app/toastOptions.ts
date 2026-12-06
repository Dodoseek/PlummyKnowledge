import type { ToastProviderProps } from '@chakra-ui/react';

/**
 * Toasts appear at the top right, above the page: never over the chat's message box or other controls at the
 * bottom of the screen. Repeated toasts with the same `id` are not stacked.
 */
export const TOAST_OPTIONS: ToastProviderProps = {
  defaultOptions: { position: 'top-right', isClosable: true, duration: 4000 },
};
