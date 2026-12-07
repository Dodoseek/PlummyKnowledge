import {
  Badge,
  Box,
  Button,
  Flex,
  IconButton,
  Link,
  Popover,
  PopoverBody,
  PopoverContent,
  PopoverHeader,
  PopoverTrigger,
  Skeleton,
  Stack,
  Text,
} from '@chakra-ui/react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { BellIcon } from '../../shared/components/icons';
import { authApi } from '../auth/authApi';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { notificationText } from './notificationText';
import {
  UNREAD_POLL_MS,
  useGetUnreadCountQuery,
  useListNotificationsQuery,
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
} from './notificationsApi';

const LIST_SIZE = 20;

function NotificationList({ onNavigate }: { onNavigate: () => void }) {
  const { t, lookup, locale } = useI18n();
  const { data: session } = authApi.endpoints.getSession.useQueryState();
  const canReadUsage = useHasPermission(PERMISSIONS.usageRead);
  const canManageProviders = useHasPermission(PERMISSIONS.providersManage);
  const list = useListNotificationsQuery({ limit: LIST_SIZE });
  const [markRead] = useMarkNotificationReadMutation();
  const time = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' });
  if (list.isError) return <ApiErrorAlert error={toApiError(list.error)} title={t('notifications.failed')} />;
  if (list.data === undefined) return <Skeleton h="80px" borderRadius="md" />;
  if (list.data.items.length === 0) return <Text color="fg.subtle">{t('notifications.empty')}</Text>;
  return (
    <Stack spacing={0} divider={<Box borderBottomWidth="1px" borderColor="border.subtle" />}>
      {list.data.items.map((notification) => {
        const text = notificationText(
          notification,
          { userId: session?.user.id, canReadUsage, canManageProviders },
          { t, lookup, locale },
        );
        const unread = notification.read_at === null;
        const read = () => {
          if (unread) void markRead(notification.id);
        };
        return (
          <Stack key={notification.id} spacing={1} py={3} data-testid="notification" data-unread={unread}>
            <Flex gap={2} align="baseline">
              {unread && (
                <Box w={2} h={2} borderRadius="full" bg="fg.accent" flexShrink={0} aria-hidden="true" />
              )}
              <Text fontWeight={unread ? 'bold' : 'medium'}>{text.title}</Text>
            </Flex>
            <Text fontSize="sm" color="fg.muted">
              {text.text}
            </Text>
            <Flex gap={3} wrap="wrap" align="center" fontSize="sm">
              <Text color="fg.subtle">{time.format(new Date(notification.created_at))}</Text>
              {text.link !== undefined && (
                <Link
                  as={RouterLink}
                  to={text.link.to}
                  color="fg.accent"
                  onClick={() => {
                    read();
                    onNavigate();
                  }}
                >
                  {text.link.label}
                </Link>
              )}
              {unread && (
                <Button size="xs" variant="ghost" onClick={read}>
                  {t('notifications.markRead')}
                </Button>
              )}
            </Flex>
          </Stack>
        );
      })}
    </Stack>
  );
}

/**
 * The bell with the number of unread notifications. Spending-limit and billing notifications go to those who manage
 * providers, and a personal limit's to its person too: others see the bell only when something is unread.
 */
export function NotificationBell({ onNavigate }: { onNavigate?: () => void }) {
  const { t, formatNumber } = useI18n();
  const canManageProviders = useHasPermission(PERMISSIONS.providersManage);
  const unread = useGetUnreadCountQuery(undefined, {
    pollingInterval: UNREAD_POLL_MS,
    refetchOnFocus: true,
  });
  const [markAll, marking] = useMarkAllNotificationsReadMutation();
  const count = unread.data?.unread ?? 0;
  if (!canManageProviders && count === 0) return null;
  return (
    <Popover placement="top-start" isLazy>
      {({ onClose }) => (
        <>
          <PopoverTrigger>
            <Box position="relative" flexShrink={0}>
              <IconButton
                aria-label={count > 0 ? t('notifications.labelUnread', { count }) : t('notifications.label')}
                icon={<BellIcon boxSize={5} />}
                variant="ghost"
                boxSize="44px"
                color="fg.muted"
              />
              {count > 0 && (
                <Badge
                  position="absolute"
                  top={1}
                  insetEnd={1}
                  colorScheme="red"
                  variant="solid"
                  borderRadius="full"
                  fontSize="2xs"
                  px={1.5}
                  pointerEvents="none"
                  aria-hidden="true"
                  data-testid="notification-count"
                >
                  {count > 99 ? '99+' : formatNumber(count)}
                </Badge>
              )}
            </Box>
          </PopoverTrigger>
          <PopoverContent w={{ base: 'calc(100vw - 32px)', sm: '380px' }} maxH="70vh" overflowY="auto">
            <PopoverHeader>
              <Flex justify="space-between" align="center" gap={2}>
                <Text fontWeight="bold">{t('notifications.title')}</Text>
                {count > 0 && (
                  <Button
                    size="xs"
                    variant="ghost"
                    isLoading={marking.isLoading}
                    onClick={() => void markAll()}
                  >
                    {t('notifications.markAll')}
                  </Button>
                )}
              </Flex>
            </PopoverHeader>
            <PopoverBody>
              <NotificationList
                onNavigate={() => {
                  onClose();
                  onNavigate?.();
                }}
              />
            </PopoverBody>
          </PopoverContent>
        </>
      )}
    </Popover>
  );
}
