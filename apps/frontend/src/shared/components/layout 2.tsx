import { Box, Flex, Heading, Stack, Text, type FlexProps } from '@chakra-ui/react';
import type { ReactNode } from 'react';

/**
 * A row of actions that never leaves its container (design system A4): it wraps on a wide screen, and on a phone
 * every button takes the full width, the first (primary) on top.
 */
export function ActionRow({ children, ...props }: FlexProps) {
  return (
    <Flex
      direction={{ base: 'column', md: 'row' }}
      wrap="wrap"
      align={{ base: 'stretch', md: 'center' }}
      gap={{ base: 2, md: 3 }}
      minW={0}
      maxW="100%"
      sx={{ '& > *': { maxWidth: '100%' } }}
      {...props}
    >
      {children}
    </Flex>
  );
}

/** The title of a page with its description and the page's main actions (they wrap under the title). */
export function PageHeader({
  title,
  description,
  badge,
  actions,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  /** Next to the title: a status or access badge. */
  badge?: ReactNode;
  actions?: ReactNode;
  /** Under the description: counters and other summary lines. */
  children?: ReactNode;
}) {
  return (
    <Flex
      direction={{ base: 'column', md: 'row' }}
      align={{ base: 'stretch', md: 'flex-start' }}
      justify="space-between"
      gap={4}
      minW={0}
    >
      <Stack spacing={2} minW={0} flex="1">
        <Flex align="center" gap={3} wrap="wrap" minW={0}>
          <Heading as="h1" size="lg" minW={0}>
            {title}
          </Heading>
          {badge}
        </Flex>
        {description !== undefined && description !== null && <Text color="fg.muted">{description}</Text>}
        {children}
      </Stack>
      {actions !== undefined && <ActionRow flexShrink={0}>{actions}</ActionRow>}
    </Flex>
  );
}

/**
 * Destructive actions apart from the rest of a card (A4.6): a divider and a red-tinted frame with the consequence
 * spelled out next to the button.
 */
export function DangerZone({
  title,
  description,
  children,
}: {
  title: string;
  description: string;
  children: ReactNode;
}) {
  return (
    <Box borderWidth="1px" borderColor="status.danger" borderRadius="xl" p={4} data-testid="danger-zone">
      <Stack spacing={3}>
        <Stack spacing={1}>
          <Text fontWeight={700} color="status.danger">
            {title}
          </Text>
          <Text fontSize="sm" color="fg.muted">
            {description}
          </Text>
        </Stack>
        <ActionRow>{children}</ActionRow>
      </Stack>
    </Box>
  );
}

/** Nothing here yet: an icon in a tinted circle, one sentence and, when it helps, one action. */
export function EmptyState({
  icon,
  text,
  action,
}: {
  icon?: ReactNode;
  text: ReactNode;
  action?: ReactNode;
}) {
  return (
    <Stack align="center" textAlign="center" spacing={3} py={8} px={4} data-testid="empty-state">
      {icon !== undefined && (
        <Flex
          boxSize={12}
          borderRadius="full"
          bg="bg.active"
          color="fg.accent"
          align="center"
          justify="center"
        >
          {icon}
        </Flex>
      )}
      <Text color="fg.muted">{text}</Text>
      {action}
    </Stack>
  );
}
