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

import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName, messageFor } from '../../shared/api/messages';
import { useRequestPasswordResetMutation } from './authApi';

/**
 * Asks for a reset link (ADR-027). The confirmation is the same whether or not an account exists for the
 * address: the server answers `202` for every address and decides in the background.
 */
export function ForgotPasswordPage() {
  const [email, setEmail] = useState('');
  const [submitted, setSubmitted] = useState(false);
  const [sent, setSent] = useState(false);
  const [requestReset, { isLoading, error }] = useRequestPasswordResetMutation();

  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError);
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
      <Heading size="lg">Reset your password</Heading>
      <Card>
        <CardBody>
          {sent ? (
            <Stack spacing={4}>
              <Alert status="success" borderRadius="md" role="status">
                <AlertIcon />
                <AlertDescription>
                  If an account with a password exists for this address, we sent it a link to choose a new
                  password. The link is valid for 30 minutes.
                </AlertDescription>
              </Alert>
              <Text>
                No message? Check the spam folder, or <RouterLink to="/login">go back to sign in</RouterLink>.
              </Text>
            </Stack>
          ) : (
            <form onSubmit={(event) => void onSubmit(event)} noValidate>
              <Stack spacing={4}>
                <Text>
                  Enter the email of your account. We will send you a link to choose a new password.
                </Text>
                {apiError !== undefined && fields.email === undefined && (
                  <Alert status="error" borderRadius="md" role="alert">
                    <AlertIcon />
                    <AlertDescription>{messageFor(apiError)}</AlertDescription>
                  </Alert>
                )}
                <FormControl isRequired isInvalid={missing || fields.email !== undefined}>
                  <FormLabel>Email</FormLabel>
                  <Input
                    type="email"
                    name="email"
                    autoComplete="username"
                    value={email}
                    onChange={(event) => {
                      setEmail(event.target.value);
                    }}
                  />
                  <FormErrorMessage>{fields.email ?? 'Enter your email.'}</FormErrorMessage>
                </FormControl>
                <Button type="submit" colorScheme="brand" isLoading={isLoading}>
                  Send reset link
                </Button>
                <Text>
                  <RouterLink to="/login">Back to sign in</RouterLink>
                </Text>
              </Stack>
            </form>
          )}
        </CardBody>
      </Card>
    </Stack>
  );
}
