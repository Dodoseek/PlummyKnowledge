import {
  Button,
  Drawer,
  DrawerBody,
  DrawerContent,
  DrawerFooter,
  DrawerHeader,
  Modal,
  ModalBody,
  ModalContent,
  ModalFooter,
  ModalHeader,
  ModalOverlay,
} from '@chakra-ui/react';
import { screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { renderWithProviders } from '../test/utils';

const LONG = Array.from({ length: 60 }, (_, index) => <p key={index}>Field {index}</p>);

function style(element: Element) {
  return window.getComputedStyle(element);
}

/** A long form in a dialog, its body and footer wrapped in a form, as the limit and price dialogs are. */
function LongFormDialog({ scrollBehavior }: { scrollBehavior?: 'inside' | 'outside' }) {
  return (
    <Modal isOpen onClose={() => undefined} {...(scrollBehavior !== undefined ? { scrollBehavior } : {})}>
      <ModalOverlay />
      <ModalContent>
        <ModalHeader>Spending limit</ModalHeader>
        <form>
          <ModalBody data-testid="body">{LONG}</ModalBody>
          <ModalFooter data-testid="footer">
            <Button type="submit">Save limit</Button>
          </ModalFooter>
        </form>
      </ModalContent>
    </Modal>
  );
}

describe('dialogs', () => {
  it.each([undefined, 'inside', 'outside'] as const)(
    'fit the viewport and scroll only the body, keeping the footer in view (scrollBehavior %s)',
    async (scrollBehavior) => {
      renderWithProviders(<LongFormDialog {...(scrollBehavior !== undefined ? { scrollBehavior } : {})} />);
      const dialog = await screen.findByRole('dialog', { name: 'Spending limit' });
      expect(style(dialog).maxHeight).toBe('100dvh');
      expect(style(dialog).display).toBe('flex');
      expect(style(dialog).flexDirection).toBe('column');

      // The form continues the column, so the body gets a bounded height.
      const form = dialog.querySelector('form');
      expect(form).not.toBeNull();
      expect(style(form!).display).toBe('flex');
      expect(style(form!).minHeight).toBe('0px');

      const body = screen.getByTestId('body');
      expect(style(body).overflowY).toBe('auto');
      expect(style(body).minHeight).toBe('0px');
      const footer = screen.getByTestId('footer');
      expect(body).not.toContainElement(footer);
      expect(style(footer).flexShrink).toBe('0');
      expect(within(footer).getByRole('button', { name: 'Save limit' })).toBeInTheDocument();
    },
  );

  it('scroll the body of a drawer, keeping its footer in view', async () => {
    renderWithProviders(
      <Drawer isOpen onClose={() => undefined} placement="bottom">
        <DrawerContent>
          <DrawerHeader>Filters</DrawerHeader>
          <DrawerBody data-testid="body">{LONG}</DrawerBody>
          <DrawerFooter data-testid="footer">
            <Button>Apply</Button>
          </DrawerFooter>
        </DrawerContent>
      </Drawer>,
    );
    const dialog = await screen.findByRole('dialog', { name: 'Filters' });
    expect(style(dialog).maxHeight).toBe('100dvh');
    expect(style(screen.getByTestId('body')).overflowY).toBe('auto');
    expect(style(screen.getByTestId('footer')).flexShrink).toBe('0');
  });
});
