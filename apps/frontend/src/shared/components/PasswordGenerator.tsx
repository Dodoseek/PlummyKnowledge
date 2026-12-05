import { Box, Button, Code, HStack, Text, useClipboard } from '@chakra-ui/react';
import { useState } from 'react';

import { useI18n } from '../../i18n/context';
import { generatePassword } from '../auth/generatePassword';

interface PasswordGeneratorProps {
  /** The password field's current value: the generated password is shown only while the field still holds it. */
  value: string;
  /** Fills the password and its confirmation. */
  onGenerate: (password: string) => void;
}

/**
 * "Generate password" next to a new-password field. The password is made in the browser and shown once, with
 * a copy button, so that the user can keep it in a password manager; editing the field hides it.
 */
export function PasswordGenerator({ value, onGenerate }: PasswordGeneratorProps) {
  const { t } = useI18n();
  const [generated, setGenerated] = useState<string | null>(null);
  const { onCopy, hasCopied, setValue } = useClipboard('');
  const shown = generated !== null && generated === value ? generated : null;

  return (
    <Box>
      <Button
        size="sm"
        variant="outline"
        onClick={() => {
          const password = generatePassword();
          setGenerated(password);
          setValue(password);
          onGenerate(password);
        }}
      >
        {shown === null ? t('password.generate') : t('password.regenerate')}
      </Button>
      {shown !== null && (
        <Box mt={2} p={3} borderWidth="1px" borderRadius="md" data-testid="generated-password">
          <Text fontSize="sm" mb={1}>
            {t('password.generatedLabel')}
          </Text>
          <HStack spacing={2} align="center">
            <Code fontSize="md" px={2} py={1} wordBreak="break-all" aria-label={t('password.generatedLabel')}>
              {shown}
            </Code>
            <Button size="xs" onClick={onCopy}>
              {hasCopied ? t('password.copied') : t('password.copy')}
            </Button>
          </HStack>
          <Text fontSize="xs" color="fg.subtle" mt={1}>
            {t('password.generatedHint')}
          </Text>
        </Box>
      )}
    </Box>
  );
}
