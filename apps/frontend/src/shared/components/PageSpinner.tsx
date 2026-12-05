import { Center, Spinner } from '@chakra-ui/react';

import { useI18n } from '../../i18n/context';

export function PageSpinner({ label }: { label?: string }) {
  const { t } = useI18n();
  return (
    <Center py={16}>
      <Spinner size="lg" color="fg.accent" label={label ?? t('common.loading')} data-testid="page-spinner" />
    </Center>
  );
}
