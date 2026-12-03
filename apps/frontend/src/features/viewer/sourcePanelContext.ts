import { createContext, useContext, type MouseEvent } from 'react';

import type { SourceAddress } from '../chat/chatApi';

/** Opens a cited passage in the side panel of the chat; null outside the chat (links then open the page). */
export const SourcePanelContext = createContext<((address: SourceAddress) => void) | null>(null);

/**
 * Click handler for a link to the viewer: a plain click opens the panel, while a click with a modifier (new
 * tab or window) or outside the chat follows the link to the viewer page.
 */
export function useOpenSourceClick(address: SourceAddress | null) {
  const open = useContext(SourcePanelContext);
  return (event: MouseEvent) => {
    if (open === null || address === null) return;
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    open(address);
  };
}
