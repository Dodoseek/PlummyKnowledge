import {
  Box,
  Card,
  CardBody,
  Code,
  Heading,
  Step,
  StepIndicator,
  StepNumber,
  StepSeparator,
  StepStatus,
  StepTitle,
  Stepper,
  StepIcon,
  Stack,
  Text,
} from '@chakra-ui/react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError, type ApiError } from '../../shared/api/errors';
import { ErrorWithRetry } from '../../shared/components/ErrorWithRetry';
import { PageSpinner } from '../../shared/components/PageSpinner';
import {
  useGetSetupStatusQuery,
  useGetWizardStateMutation,
  type WizardState,
  type WizardStep,
} from './setupApi';
import {
  AdministratorStep,
  LanguageStep,
  MailStep,
  OrganizationStep,
  TokenStep,
  VerificationStep,
} from './wizardSteps';

export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;

/** The language step lives in the browser only (ADR-029 §6); the others are the server's (ADR-028 §3). */
type Shown = 'language' | WizardStep;

const STEPS: readonly Shown[] = ['language', 'organization', 'mail', 'administrator', 'verification'];

/**
 * The token from `/setup#token=…` (printed by `python -m plummy.cli setup link`). A pure read: the page removes
 * the fragment from the address bar in an effect, and the token stays in memory only, never in browser storage
 * (ADR-028 §3). A state initializer must not change the address: StrictMode runs it twice.
 */
function tokenFromHash(hash: string): string {
  return new URLSearchParams(hash.replace(/^#/, '')).get('token')?.trim() ?? '';
}

/** Errors after which the token must be entered again, or the wizard is over. */
function isFatal(error: ApiError): boolean {
  return error.code === 'setup_token_invalid' || error.code === 'setup_already_completed';
}

export function SetupPage() {
  const { t } = useI18n();
  const navigate = useNavigate();
  const location = useLocation();
  const status = useGetSetupStatusQuery();
  const [token, setToken] = useState<string>(() => tokenFromHash(location.hash));
  const [state, setState] = useState<WizardState | null>(null);
  const [viewed, setViewed] = useState<Shown | null>(null);
  const [tokenError, setTokenError] = useState<ApiError | undefined>(undefined);
  const [loadState, { isLoading: isLoadingState }] = useGetWizardStateMutation();

  const open = useCallback(
    async (candidate: string) => {
      setTokenError(undefined);
      try {
        const loaded = await loadState({ bootstrap_token: candidate }).unwrap();
        setToken(candidate);
        setState(loaded);
        // A wizard that has not started opens on the language; a resumed one on its step.
        setViewed(loaded.step === 'organization' && loaded.organization_name === null ? 'language' : null);
      } catch (error) {
        const apiError = toApiError(error as Parameters<typeof toApiError>[0]);
        setToken('');
        setState(null);
        setTokenError(apiError);
        if (apiError.code === 'setup_already_completed') void status.refetch();
      }
    },
    [loadState, status],
  );

  useEffect(() => {
    if (location.hash !== '') {
      void navigate({ pathname: location.pathname, search: location.search }, { replace: true });
    }
  }, [location.hash, location.pathname, location.search, navigate]);

  // A token from the link: open the wizard at once (once).
  const opened = useRef(false);
  useEffect(() => {
    if (!opened.current && token !== '' && state === null && status.data?.status === 'uninitialized') {
      opened.current = true;
      void open(token);
    }
  }, [token, state, status.data?.status, open]);

  const onState = useCallback((next: WizardState, stayOn?: WizardStep) => {
    setState(next);
    setViewed(stayOn ?? null);
  }, []);

  /** A step failed with a stale token or a finished setup: back to the token, or to sign in. */
  const onFatal = useCallback(
    (error: ApiError) => {
      if (!isFatal(error)) return false;
      setState(null);
      setToken('');
      setTokenError(error);
      if (error.code === 'setup_already_completed') void status.refetch();
      return true;
    },
    [status],
  );

  if (status.isLoading) {
    return <PageSpinner />;
  }
  if (status.isError || status.data === undefined) {
    return (
      <ErrorWithRetry
        error={toApiError(status.error)}
        title={t('setup.stateFailed')}
        onRetry={() => void status.refetch()}
      />
    );
  }
  if (status.data.status === 'initialized') {
    return <Navigate to="/login" replace />;
  }
  if (!status.data.web_setup_enabled) {
    return (
      <Stack maxW="2xl" mx="auto" spacing={4}>
        <Heading as="h1" size="lg" textAlign="center">
          {t('setup.title')}
        </Heading>
        <Text>
          {t('setup.webDisabled')} <Code>python -m plummy.cli admin create</Code>.
        </Text>
      </Stack>
    );
  }

  if (state === null) {
    return (
      <Stack maxW="2xl" mx="auto" spacing={6}>
        <Stack spacing={2}>
          <Heading as="h1" size="lg" textAlign="center">
            {t('setup.title')}
          </Heading>
          <Text color="fg.subtle">{t('setup.wizard.welcome')}</Text>
        </Stack>
        <Card>
          <CardBody>
            {isLoadingState ? (
              <PageSpinner />
            ) : (
              <TokenStep
                error={tokenError}
                isLoading={isLoadingState}
                onSubmit={(candidate) => {
                  void open(candidate);
                }}
              />
            )}
          </CardBody>
        </Card>
      </Stack>
    );
  }

  const current = viewed ?? state.step;
  const reached = STEPS.indexOf(state.step);
  const index = STEPS.indexOf(current);
  const props = { state, token, onState, onFatal };

  return (
    <Stack maxW="2xl" mx="auto" spacing={6}>
      <Heading as="h1" size="lg" textAlign="center">
        {t('setup.title')}
      </Heading>
      <Stepper index={index} size="sm" colorScheme="brand" aria-label={t('setup.wizard.progress')}>
        {STEPS.map((name, position) => (
          <Step
            key={name}
            onClick={() => {
              if (position <= reached) setViewed(name);
            }}
            style={{ cursor: position <= reached ? 'pointer' : 'default' }}
          >
            <StepIndicator>
              <StepStatus complete={<StepIcon />} incomplete={<StepNumber />} active={<StepNumber />} />
            </StepIndicator>
            <Box flexShrink={0} display={{ base: position === index ? 'block' : 'none', md: 'block' }}>
              <StepTitle>{t(`setup.wizard.step.${name}`)}</StepTitle>
            </Box>
            <StepSeparator />
          </Step>
        ))}
      </Stepper>
      <Card>
        <CardBody>
          {current === 'language' && (
            <LanguageStep
              onNext={() => {
                setViewed(null);
              }}
            />
          )}
          {current === 'organization' && <OrganizationStep {...props} />}
          {current === 'mail' && <MailStep {...props} />}
          {current === 'administrator' && <AdministratorStep {...props} />}
          {current === 'verification' && (
            <VerificationStep
              {...props}
              onDone={() => {
                void navigate('/', { replace: true });
              }}
            />
          )}
        </CardBody>
      </Card>
    </Stack>
  );
}
