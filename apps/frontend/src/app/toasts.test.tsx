import { Button, useToast } from '@chakra-ui/react';
import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { renderWithProviders } from '../test/utils';

function Notify() {
  const toast = useToast();
  return (
    <Button
      onClick={() => {
        toast({ title: 'Copied', status: 'success' });
      }}
    >
      Notify
    </Button>
  );
}

describe('toasts', () => {
  it('appear at the top right, away from the chat message box at the bottom', async () => {
    const user = userEvent.setup();
    renderWithProviders(<Notify />);
    await user.click(screen.getByRole('button', { name: 'Notify' }));
    const title = await screen.findByText('Copied');
    expect(title.closest('[id^="chakra-toast-manager-"]')).toHaveAttribute(
      'id',
      'chakra-toast-manager-top-right',
    );
  });
});
