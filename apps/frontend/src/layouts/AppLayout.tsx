import { Box } from '@chakra-ui/react';
import { Outlet } from 'react-router';

/** Root of every route: the sign-in pages use AuthLayout, the signed-in app the chat shell (ChatShell). */
export function AppLayout() {
  return (
    <Box minH="100dvh" bg="bg.canvas">
      <Outlet />
    </Box>
  );
}
