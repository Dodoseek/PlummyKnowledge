import {
  Alert,
  AlertDescription,
  AlertIcon,
  AlertTitle,
  Badge,
  Box,
  Button,
  Checkbox,
  Code,
  HStack,
  Stack,
  Text,
  useClipboard,
} from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n } from '../../i18n/context';
import { ActionRow } from '../../shared/components/layout';
import { absoluteLink, type ActivationLink, type Role, type UserStatus } from './adminApi';
import { useRoleText } from './roleText';
import type { CursorPager } from './useCursorPager';

const STATUS_COLORS: Record<UserStatus, string> = { active: 'green', invited: 'blue', disabled: 'gray' };

export function StatusBadge({ status }: { status: UserStatus }) {
  const { lookup } = useI18n();
  return <Badge colorScheme={STATUS_COLORS[status]}>{lookup(`userStatus.${status}`) ?? status}</Badge>;
}

/** The activation link is shown once: it is not stored anywhere in the browser. */
export function ActivationLinkNotice({ link }: { link: ActivationLink }) {
  const { t, formatDateTime } = useI18n();
  const url = absoluteLink(link.url);
  const { onCopy, hasCopied } = useClipboard(url);
  return (
    <Alert status="info" borderRadius="md" alignItems="flex-start" data-testid="activation-link">
      <AlertIcon />
      <Box flex="1" minW={0}>
        <AlertTitle>{t('activation.title')}</AlertTitle>
        <AlertDescription>
          <Stack spacing={2}>
            <Text>{t('activation.hint', { expires: formatDateTime(link.expires_at) })}</Text>
            <Code p={2} wordBreak="break-all" whiteSpace="normal">
              {url}
            </Code>
            <Button size="sm" alignSelf="flex-start" onClick={onCopy}>
              {hasCopied ? t('common.copied') : t('activation.copy')}
            </Button>
          </Stack>
        </AlertDescription>
      </Box>
    </Alert>
  );
}

interface RoleCheckboxesProps {
  roles: Role[];
  value: string[];
  onChange: (value: string[]) => void;
  exclude?: string[];
  isDisabled?: boolean;
}

export function RoleCheckboxes({
  roles,
  value,
  onChange,
  exclude = [],
  isDisabled = false,
}: RoleCheckboxesProps) {
  const roleText = useRoleText();
  return (
    <Stack spacing={2}>
      {roles
        .filter((role) => !exclude.includes(role.key))
        .map((role) => (
          <Checkbox
            key={role.key}
            isChecked={value.includes(role.key)}
            isDisabled={isDisabled}
            alignItems="flex-start"
            sx={{ '.chakra-checkbox__control': { mt: 1 } }}
            onChange={(event) => {
              onChange(event.target.checked ? [...value, role.key] : value.filter((key) => key !== role.key));
            }}
          >
            <Text as="span" display="block" fontWeight={700}>
              {roleText.name(role)}
            </Text>{' '}
            <Text as="span" display="block" color="fg.subtle" fontSize="sm">
              {roleText.description(role)}
            </Text>
          </Checkbox>
        ))}
    </Stack>
  );
}

/** A destructive action that needs a second click to confirm. */
export function ConfirmButton({
  label,
  confirmLabel,
  onConfirm,
  isLoading = false,
}: {
  label: string;
  confirmLabel: string;
  onConfirm: () => void;
  isLoading?: boolean;
}) {
  const { t } = useI18n();
  const [armed, setArmed] = useState(false);
  if (!armed) {
    return (
      <Button
        size="sm"
        variant="danger"
        onClick={() => {
          setArmed(true);
        }}
      >
        {label}
      </Button>
    );
  }
  return (
    <ActionRow>
      <Button size="sm" variant="dangerSolid" onClick={onConfirm} isLoading={isLoading} autoFocus>
        {confirmLabel}
      </Button>
      <Button
        size="sm"
        variant="ghost"
        onClick={() => {
          setArmed(false);
        }}
      >
        {t('common.cancel')}
      </Button>
    </ActionRow>
  );
}

export function Pager({ pager, nextCursor }: { pager: CursorPager; nextCursor: string | null | undefined }) {
  const { t } = useI18n();
  return (
    <HStack justify="flex-end" spacing={3} wrap="wrap">
      <Text fontSize="sm" color="fg.subtle">
        {t('pager.page', { page: pager.page })}
      </Text>
      <Button size="sm" onClick={pager.previous} isDisabled={pager.page === 1}>
        {t('pager.previous')}
      </Button>
      <Button
        size="sm"
        onClick={() => {
          if (nextCursor) pager.next(nextCursor);
        }}
        isDisabled={nextCursor === null || nextCursor === undefined}
      >
        {t('pager.next')}
      </Button>
    </HStack>
  );
}
