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

import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { useCompletePasswordResetMutation } from './authApi';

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
        <Heading size="lg">Choose a new password</Heading>
        <Alert status="error" borderRadius="md" role="alert">
          <AlertIcon />
          <AlertDescription>
            {linkInvalid
              ? messageFor(apiError)
              : 'This page needs the full link from the password reset message.'}
          </AlertDescription>
        </Alert>
        <Text>
          <RouterLink to="/forgot-password">Ask for a new link</RouterLink> or{' '}
          <RouterLink to="/login">sign in</RouterLink>.
        </Text>
      </Stack>
    );
  }

  const fields = fieldErrorsByName(apiError);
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
      <Heading size="lg">Choose a new password</Heading>
      <Card>
        <CardBody>
          <form onSubmit={(event) => void onSubmit(event)} noValidate>
            <Stack spacing={4}>
              {apiError !== undefined && fields.password === undefined && (
                <Alert status="error" borderRadius="md" role="alert">
                  <AlertIcon />
                  <AlertDescription>{messageFor(apiError)}</AlertDescription>
                </Alert>
              )}
              <FormControl isRequired isInvalid={missing || fields.password !== undefined}>
                <FormLabel>New password</FormLabel>
                <Input
                  type="password"
                  name="password"
                  autoComplete="new-password"
                  value={password}
                  onChange={(event) => {
                    setPassword(event.target.value);
                  }}
                />
                <FormErrorMessage>{fields.password ?? 'Choose a password.'}</FormErrorMessage>
                <FormHelperText>At least 12 characters. A long passphrase is best.</FormHelperText>
              </FormControl>
              <FormControl isRequired isInvalid={mismatch}>
                <FormLabel>Repeat password</FormLabel>
                <Input
                  type="password"
                  name="confirmation"
                  autoComplete="new-password"
                  value={confirmation}
                  onChange={(event) => {
                    setConfirmation(event.target.value);
                  }}
                />
                <FormErrorMessage>The passwords do not match.</FormErrorMessage>
              </FormControl>
              <Text fontSize="sm" color="fg.muted">
                You will be signed out everywhere, then sign in with the new password.
              </Text>
              <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                Set new password
              </Button>
            </Stack>
          </form>
        </CardBody>
      </Card>
    </Stack>
  );
}
