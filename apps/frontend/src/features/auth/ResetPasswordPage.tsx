import {
  Alert,
  AlertDescription,
  AlertIcon,
  Button,
  Card,
  CardBody,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  Input,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useEffect, useState, type FormEvent } from 'react';
import { Link as RouterLink, useLocation, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { useCompletePasswordResetMutation } from './authApi';
import { PasswordGenerator } from '../../shared/components/PasswordGenerator';

const TOKEN_PARAM = 'token';

/** The token is in the URL fragment (ADR-027 §2): browsers never send it to servers or in `Referer`. */
function tokenFromHash(hash: string): string | null {
  const value = new URLSearchParams(hash.replace(/^#/, '')).get(TOKEN_PARAM);
  return value !== null && value.trim() !== '' ? value.trim() : null;
}

/**
 * A new password from the one-time link of the reset message. The token lives only in this component's
 * state: it is removed from the address bar right away and never stored in Redux or browser storage.
 */
export function ResetPasswordPage() {
  const { t, lookup } = useI18n();
  const location = useLocation();
  const navigate = useNavigate();
  const [token] = useState(() => tokenFromHash(location.hash));
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [completeReset, { isLoading, error }] = useCompletePasswordResetMutation();

  useEffect(() => {
    if (location.hash !== '') {
      void navigate({ pathname: location.pathname, search: location.search }, { replace: true });
    }
  }, [location.hash, location.pathname, location.search, navigate]);

  const apiError = error === undefined ? undefined : toApiError(error);
  const linkInvalid = apiError?.code === 'password_reset_token_invalid';

  if (token === null || linkInvalid) {
    return (
      <Stack maxW="md" mx="auto" spacing={4}>
        <Heading as="h1" size="lg" textAlign="center">
          {t('reset.title')}
        </Heading>
        <Alert status="error" borderRadius="md" role="alert">
          <AlertIcon />
          <AlertDescription>
            {linkInvalid ? messageFor(apiError, lookup) : t('reset.needLink')}
          </AlertDescription>
        </Alert>
        <Text>
          <RouterLink to="/forgot-password">{t('reset.askNewLink')}</RouterLink> {t('common.or')}{' '}
          <RouterLink to="/login">{t('reset.signIn')}</RouterLink>.
        </Text>
      </Stack>
    );
  }

  const fields = fieldErrorsByName(apiError, lookup);
  const mismatch = submitted && password !== confirmation;
  const missing = submitted && password === '';

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSubmitted(true);
    if (password === '' || password !== confirmation) return;
    try {
      await completeReset({ token, password }).unwrap();
      void navigate('/login?reset=done', { replace: true });
    } catch {
      // Shown below; the link stays usable after a password policy error.
    }
  };

  return (
    <Stack maxW="md" mx="auto" spacing={6}>
      <Heading as="h1" size="lg" textAlign="center">
        {t('reset.title')}
      </Heading>
      <Card>
        <CardBody>
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
            <Stack spacing={4}>
              {apiError !== undefined && fields.password === undefined && (
                <Alert status="error" borderRadius="md" role="alert">
                  <AlertIcon />
                  <AlertDescription>{messageFor(apiError, lookup)}</AlertDescription>
                </Alert>
              )}
              <FormControl isRequired isInvalid={missing || fields.password !== undefined}>
                <FormLabel>{t('password.new')}</FormLabel>
                <Input
                  type="password"
                  name="password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(event) => {
                    setPassword(event.target.value);
                  }}
                />
                <FormErrorMessage>{fields.password ?? t('password.choose')}</FormErrorMessage>
                <FormHelperText>{t('password.hint')}</FormHelperText>
              </FormControl>
              <PasswordGenerator
                value={password}
                onGenerate={(generated) => {
                  setPassword(generated);
                  setConfirmation(generated);
                }}
              />
              <FormControl isRequired isInvalid={mismatch}>
                <FormLabel>{t('password.repeat')}</FormLabel>
                <Input
                  type="password"
                  name="confirmation"
                  autoComplete="new-password"
                  value={confirmation}
                  onChange={(event) => {
                    setConfirmation(event.target.value);
                  }}
                />
                <FormErrorMessage>{t('password.mismatch')}</FormErrorMessage>
              </FormControl>
              <Text fontSize="sm" color="fg.muted">
                {t('reset.signedOutNote')}
              </Text>
              <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                {t('reset.submit')}
              </Button>
            </Stack>
          </form>
        </CardBody>
      </Card>
    </Stack>
  );
}
