import {
  Alert,
  AlertDescription,
  AlertIcon,
  AlertTitle,
  Badge,
  Box,
  Card,
  CardBody,
  CardHeader,
  CloseButton,
  Flex,
  Heading,
  HStack,
  Link,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState } from 'react';

import type { MessageKey } from '../../i18n/catalogs';
import { useI18n } from '../../i18n/context';
import { REPOSITORY_URL } from '../../shared/config/attribution';
import { readDismissedVersion, writeDismissedVersion } from './dismissal';
import type { UpdateStatus } from './updatesApi';
import { useUpdateStatus } from './useUpdateStatus';

const UPGRADE_GUIDE_URL = `${REPOSITORY_URL}/blob/main/docs/guides/upgrade.md`;
/* A new tab without a handle on this window or a Referer with the instance address. */
const EXTERNAL = { target: '_blank', rel: 'noopener noreferrer' } as const;

const ERRORS: Record<NonNullable<UpdateStatus['last_error']>, MessageKey> = {
  egress_denied: 'updates.error.egress_denied',
  unavailable: 'updates.error.unavailable',
  rate_limited: 'updates.error.rate_limited',
  invalid_response: 'updates.error.invalid_response',
};

/** "Version X.Y.Z is available" on the settings page, until it is closed for that version. */
export function UpdateBanner() {
  const { t } = useI18n();
  const status = useUpdateStatus();
  const [dismissed, setDismissed] = useState(readDismissedVersion);
  const latest = status?.latest;
  if (status?.update_available !== true || !latest || dismissed === latest.version) return null;
  return (
    <Alert status="info" borderRadius="xl" alignItems="flex-start" data-testid="update-banner">
      <AlertIcon />
      <Box flex="1">
        <AlertTitle>{t('updates.available', { version: latest.version })}</AlertTitle>
        <AlertDescription display="block">
          <Text>{status.major_upgrade ? t('updates.majorHint') : t('updates.hint')}</Text>
          <HStack spacing={4} mt={1} flexWrap="wrap">
            <Link href={latest.release_url} {...EXTERNAL} fontWeight={600}>
              {t('updates.releaseNotes')}
            </Link>
            <Link href={UPGRADE_GUIDE_URL} {...EXTERNAL} fontWeight={600}>
              {t('updates.guide')}
            </Link>
          </HStack>
        </AlertDescription>
      </Box>
      <CloseButton
        aria-label={t('updates.dismiss')}
        size="sm"
        onClick={() => {
          writeDismissedVersion(latest.version);
          setDismissed(latest.version);
        }}
      />
    </Alert>
  );
}

/** The installed version and the state of the release check, next to the system status. */
export function UpdateStatusCard() {
  const { t, formatDateTime } = useI18n();
  const status = useUpdateStatus();
  if (!status) return null;
  const { latest } = status;
  return (
    <Card variant="outline" data-testid="update-status">
      <CardHeader pb={0}>
        <Heading size="md">{t('updates.title')}</Heading>
      </CardHeader>
      <CardBody>
        <Stack spacing={2}>
          <Flex gap={2} align="center" wrap="wrap">
            <Text fontWeight="semibold">{t('updates.current')}</Text>
            <Text data-testid="installed-version">{status.current_version}</Text>
            {status.check_enabled && latest && !status.update_available && (
              <Badge colorScheme="green">{t('updates.upToDate')}</Badge>
            )}
          </Flex>
          {!status.check_enabled ? (
            <Text fontSize="sm" color="fg.muted" data-testid="update-check-off">
              {t('updates.checkOff')}
            </Text>
          ) : (
            <>
              {latest && (
                <Flex gap={2} align="center" wrap="wrap">
                  <Text fontWeight="semibold">{t('updates.latest')}</Text>
                  <Link href={latest.release_url} {...EXTERNAL}>
                    {latest.version}
                  </Link>
                  {status.update_available && <Badge colorScheme="orange">{t('updates.badge')}</Badge>}
                </Flex>
              )}
              <Text fontSize="sm" color="fg.muted">
                {status.checked_at
                  ? t('updates.checkedAt', { time: formatDateTime(status.checked_at) })
                  : t('updates.notChecked')}
              </Text>
              {status.last_error && (
                <Text fontSize="sm" color="status.warning" data-testid="update-error">
                  {t(ERRORS[status.last_error])}
                </Text>
              )}
            </>
          )}
          <Link href={UPGRADE_GUIDE_URL} {...EXTERNAL} fontSize="sm">
            {t('updates.guide')}
          </Link>
        </Stack>
      </CardBody>
    </Card>
  );
}
