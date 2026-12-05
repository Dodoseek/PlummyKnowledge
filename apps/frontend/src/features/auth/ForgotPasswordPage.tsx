import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  FormControl,
  FormErrorMessage,
  FormLabel,
  Heading,
  Input,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { useRequestPasswordResetMutation } from './authApi';

/**
 * Asks for a reset link (ADR-027). The confirmation is the same whether or not an account exists for the
 * address: the server answers `202` for every address and decides in the background.
 */
export function ForgotPasswordPage() {
  const { t, lookup } = useI18n();
  const [email, setEmail] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [sent, setSent] = useState(false);
  const [requestReset, { isLoading, error }] = useRequestPasswordResetMutation();

  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const missing = submitted && email.trim() === '';

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (email.trim() === '') return;
    try {
      await requestReset({ email: email.trim() }).unwrap();
      setSent(true);
    } catch {
      // Shown below.
    }
  };

  return (
    <Stack maxW="md" mx="auto" spacing={6}>
      <Heading as="h1" size="lg" textAlign="center">
        {t('forgot.title')}
      </Heading>
      <Card>
        <CardBody>
          {sent ? (
            <Stack spacing={4}>
              <Alert status="success" borderRadius="md" role="status">
                <AlertIcon />
                <AlertDescription>{t('forgot.sent')}</AlertDescription>
              </Alert>
              <Text>
                {t('forgot.noMessage')} <RouterLink to="/login">{t('forgot.goBack')}</RouterLink>.
              </Text>
            </Stack>
          ) : (
            <form onSubmit={(event) => void onSubmit(event)} noValidate>
              <Stack spacing={4}>
                <Text>{t('forgot.intro')}</Text>
                {apiError !== undefined && fields.email === undefined && (
                  <Alert status="error" borderRadius="md" role="alert">
                    <AlertIcon />
                    <AlertDescription>{messageFor(apiError, lookup)}</AlertDescription>
                  </Alert>
                )}
                <FormControl isRequired isInvalid={missing || fields.email !== undefined}>
                  <FormLabel>{t('common.email')}</FormLabel>
                  <Input
                    type="email"
                    name="email"
                    autoComplete="username"
                    value={email}
                    onChange={(event) => {
                      setEmail(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{fields.email ?? t('login.emailMissing')}</FormErrorMessage>
                </FormControl>
                <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                  {t('forgot.submit')}
                </Button>
                <Text>
                  <RouterLink to="/login">{t('forgot.back')}</RouterLink>
                </Text>
              </Stack>
            </form>
          )}
        </CardBody>
      </Card>
    </Stack>
  );
}
