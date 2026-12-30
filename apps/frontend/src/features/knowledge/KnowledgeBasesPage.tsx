import {
  Box,
  Button,
  Card,
  CardBody,
  CardHeader,
  Collapse,
  FormControl,
  FormErrorMessage,
  FormHelperText,
  FormLabel,
  Heading,
  Input,
  Link,
  Stack,
  Table,
  TableContainer,
  Tbody,
  Td,
  Text,
  Textarea,
  Th,
  Thead,
  Tr,
} from '@chakra-ui/react';
import { useState, type FormEvent } from 'react';
import { Link as RouterLink, useNavigate } from 'react-router';

import { useI18n } from '../../i18n/context';
import { toApiError } from '../../shared/api/errors';
import { fieldErrorsByName } from '../../shared/api/messages';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { PageSpinner } from '../../shared/components/PageSpinner';
import { EmptyState, PageHeader } from '../../shared/components/layout';
import { FolderIcon } from '../../shared/components/icons';
import { Pager } from '../admin/components';
import { useCursorPager } from '../admin/useCursorPager';
import { PERMISSIONS, useHasPermission } from '../auth/permissions';
import { useGetEmbeddingProvidersQuery } from '../providers/localModelApi';
import { useListEmbeddingProfilesQuery } from '../providers/providersApi';
import { AccessBadge, IndexingSummary } from './components';
import { useCreateKnowledgeBaseMutation, useListKnowledgeBasesQuery } from './knowledgeApi';
import { Select } from '../../shared/components/Select';

function CreateKnowledgeBaseForm() {
  const { t, lookup } = useI18n();
  const navigate = useNavigate();
  const canReadProfiles = useHasPermission(PERMISSIONS.providersRead);
  const profiles = useListEmbeddingProfilesQuery({}, { skip: !canReadProfiles });
  // Chosen in the settings for new knowledge bases (ADR-043 §6).
  const installation = useGetEmbeddingProvidersQuery(undefined, { skip: !canReadProfiles });
  const active = (profiles.data?.items ?? []).filter((profile) => profile.status === 'active');
  const [createKnowledgeBase, { isLoading, error }] = useCreateKnowledgeBaseMutation();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [profileId, setProfileId] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);
  const apiError = error === undefined ? undefined : toApiError(error);
  const fields = fieldErrorsByName(apiError, lookup);
  const chosen = active.find((profile) => profile.id === installation.data?.default_embedding_profile_id);
  // Without a choice, the standard profile set up with the first provider, else the first active one: most people never choose.
  const standard = active.find((profile) => profile.name.startsWith(t('profiles.defaultName'))) ?? active[0];
  const selectedProfile = profileId !== '' ? profileId : ((chosen ?? standard)?.id ?? '');

  const onSubmit = async (event: FormEvent) => {
    event.preventDefault();
    try {
      const created = await createKnowledgeBase({
        name: name.trim(),
        ...(description.trim() !== '' ? { description: description.trim() } : {}),
        embedding_profile_id: selectedProfile,
      }).unwrap();
      void navigate(`/knowledge-bases/${encodeURIComponent(created.id)}`);
    } catch {
      // Shown below.
    }
  };

  let body;
  if (!canReadProfiles) {
    body = <Text color="fg.subtle">{t('kb.profilesNeedPermission')}</Text>;
  } else if (profiles.isLoading || installation.isLoading) {
    body = <PageSpinner />;
  } else if (profiles.isError) {
    body = <ApiErrorAlert error={toApiError(profiles.error)} title={t('kb.profilesFailed')} />;
  } else if (active.length === 0) {
    body = (
      <Text color="fg.subtle">
        {t('kb.addProfileBefore')}{' '}
        <Link as={RouterLink} to="/admin/providers" color="fg.accent">
          {t('kb.addProfileLink')}
        </Link>
        {t('kb.addProfileAfter')}
      </Text>
    );
  } else {
    body = (
      <form onSubmit={(event) => void onSubmit(event)} noValidate>
        <Stack spacing={4}>
          <FormControl isRequired isInvalid={fields.name !== undefined}>
            <FormLabel>{t('common.name')}</FormLabel>
            <Input
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
            <FormErrorMessage>{fields.name}</FormErrorMessage>
          </FormControl>
          <FormControl isInvalid={fields.description !== undefined}>
            <FormLabel>{t('common.description')}</FormLabel>
            <Textarea
              value={description}
              rows={2}
              onChange={(event) => {
                setDescription(event.target.value);
              }}
            />
            <FormErrorMessage>{fields.description}</FormErrorMessage>
          </FormControl>
          <Stack spacing={2}>
            <Button
              variant="link"
              size="sm"
              alignSelf="flex-start"
              aria-expanded={showAdvanced || fields.embedding_profile_id !== undefined}
              onClick={() => {
                setShowAdvanced((value) => !value);
              }}
            >
              {t('kb.advanced')}
            </Button>
            <Collapse in={showAdvanced || fields.embedding_profile_id !== undefined} animateOpacity>
              <Box pt={2}>
                <FormControl isInvalid={fields.embedding_profile_id !== undefined}>
                  <FormLabel>{t('kb.embeddingProfile')}</FormLabel>
                  <Select
                    value={selectedProfile}
                    onChange={setProfileId}
                    options={active.map((profile) => ({
                      value: profile.id,
                      label: profile.name,
                      description: `${profile.model_id}, ${String(profile.dimensions)}`,
                    }))}
                  />
                  <FormErrorMessage>{fields.embedding_profile_id}</FormErrorMessage>
                  <FormHelperText>{t('kb.profileFixed')}</FormHelperText>
                </FormControl>
              </Box>
            </Collapse>
          </Stack>
          {apiError !== undefined && Object.keys(fields).length === 0 && (
            <ApiErrorAlert error={apiError} title={t('kb.notCreated')} />
          )}
          <Button
            type="submit"
            variant="primary"
            alignSelf={{ base: 'stretch', md: 'flex-start' }}
            isLoading={isLoading}
          >
            {t('kb.create')}
          </Button>
        </Stack>
      </form>
    );
  }

  return (
    <Card>
      <CardHeader pb={0}>
        <Heading as="h2" size="md">
          {t('kb.new')}
        </Heading>
      </CardHeader>
      <CardBody>{body}</CardBody>
    </Card>
  );
}

/** Knowledge bases the user can read; the backend filters the list by access. */
export function KnowledgeBasesPage() {
  const { t } = useI18n();
  const canManage = useHasPermission(PERMISSIONS.knowledgeBasesManage);
  const pager = useCursorPager();
  const list = useListKnowledgeBasesQuery(pager.cursor !== undefined ? { cursor: pager.cursor } : {});

  return (
    <Stack spacing={6}>
      <PageHeader title={t('kb.title')} />
      {canManage && <CreateKnowledgeBaseForm />}
      <Card>
        <CardBody>
          {list.isLoading && <PageSpinner />}
          {list.isError && <ApiErrorAlert error={toApiError(list.error)} title={t('kb.loadFailed')} />}
          {list.data !== undefined && (
            <Stack spacing={4}>
              {list.data.items.length === 0 ? (
                <EmptyState
                  icon={<FolderIcon boxSize={6} />}
                  text={canManage ? t('kb.emptyManage') : t('kb.emptyRead')}
                />
              ) : (
                <TableContainer>
                  <Table size="sm">
                    <Thead>
                      <Tr>
                        <Th>{t('common.name')}</Th>
                        <Th>{t('kb.documents')}</Th>
                        <Th>{t('kb.access')}</Th>
                      </Tr>
                    </Thead>
                    <Tbody>
                      {list.data.items.map((kb) => (
                        <Tr key={kb.id}>
                          <Td whiteSpace="normal">
                            <Link
                              as={RouterLink}
                              to={`/knowledge-bases/${encodeURIComponent(kb.id)}`}
                              color="fg.accent"
                              fontWeight="medium"
                            >
                              {kb.name}
                            </Link>
                            {kb.description !== null && (
                              <Text fontSize="sm" color="fg.subtle" noOfLines={1}>
                                {kb.description}
                              </Text>
                            )}
                          </Td>
                          <Td>
                            <IndexingSummary indexing={kb.indexing} />
                          </Td>
                          <Td>
                            <AccessBadge level={kb.my_access_level} />
                          </Td>
                        </Tr>
                      ))}
                    </Tbody>
                  </Table>
                </TableContainer>
              )}
              <Pager pager={pager} nextCursor={list.data.next_cursor} />
            </Stack>
          )}
        </CardBody>
      </Card>
    </Stack>
  );
}
