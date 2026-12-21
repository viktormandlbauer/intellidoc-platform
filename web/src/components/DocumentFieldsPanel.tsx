import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Loader,
  Paper,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Title,
  Tooltip,
} from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { IconCheck, IconEraser, IconPencil, IconRefresh, IconX } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  api,
  errorMessage,
  unwrap,
  type DocumentFields,
  type DocumentInfo,
  type ExtractionStatus,
  type Schemas,
} from '../api/client'
import { queryKeys, useDocumentFields, useRepository, useRepositoryTemplates } from '../api/queries'
import { canChangeDocument } from '../auth/permissions'
import { useCurrentUser } from '../auth/useAuth'
import { EXTRACTION_STATUS_LABELS } from '../extraction/fields'

type TemplateField = Schemas['TemplateFieldResponse']

const STATUS_COLORS: Record<ExtractionStatus, string> = {
  pending: 'gray',
  extracting: 'blue',
  extracted: 'green',
  failed: 'red',
}

const NO_TEMPLATE = ''

interface Props {
  document: DocumentInfo
  onGoToPage: (page: number, field?: string) => void
}

/** A document's template, extraction status and values (US-21, US-22, REQ-EXT-7..9). */
export function DocumentFieldsPanel({ document, onGoToPage }: Props) {
  const user = useCurrentUser()
  const queryClient = useQueryClient()
  const repository = useRepository(document.repository_id)
  const fields = useDocumentFields(document.id, document.status)
  const templateId = fields.data?.template?.id
  // The template's fields, so fields without a value can be set too.
  const template = useQuery({
    queryKey: ['templates', templateId, fields.data?.template?.version],
    enabled: templateId !== undefined,
    queryFn: async () =>
      unwrap(await api.GET('/api/v1/templates/{template_id}', { params: { path: { template_id: templateId! } } })),
  })
  const canChange =
    repository.data !== undefined && canChangeDocument(repository.data.role, document.uploader.id, user.id)
  const available = useRepositoryTemplates(canChange ? document.repository_id : undefined)

  const update = (data: DocumentFields) => queryClient.setQueryData(queryKeys.extraction(document.id), data)
  const path = { params: { path: { document_id: document.id } } }

  const setTemplate = useMutation({
    mutationFn: async (id: string | null) =>
      unwrap(
        await api.PUT('/api/v1/documents/{document_id}/extraction/template', { ...path, body: { template_id: id } }),
      ),
    onSuccess: update,
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })
  const restart = useMutation({
    mutationFn: async () => unwrap(await api.POST('/api/v1/documents/{document_id}/extraction/restart', path)),
    onSuccess: update,
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  if (fields.isPending) return <Loader size="sm" />
  if (fields.isError) return <Alert color="red">{errorMessage(fields.error)}</Alert>

  const data = fields.data
  const values = new Map(data.values.map((v) => [v.key, v]))
  const specs: TemplateField[] =
    template.data?.fields ??
    data.values.map((v) => ({ key: v.key, label: v.label, type: v.type, choices: [], instruction: null }))

  return (
    <Paper withBorder p="md">
      <Stack gap="sm">
        <Group justify="space-between" gap="sm">
          <Group gap="xs" miw={0}>
            <Title order={5}>Extracted fields</Title>
            {data.template && (
              <Badge variant="default" tt="none" maw="100%">
                {data.template.name}
              </Badge>
            )}
            {data.status && (
              <Badge color={STATUS_COLORS[data.status]} variant="dot">
                {EXTRACTION_STATUS_LABELS[data.status]}
              </Badge>
            )}
            {data.outdated && (
              <Tooltip label="The template changed since the values were extracted">
                <Badge color="orange" variant="light">
                  Outdated
                </Badge>
              </Tooltip>
            )}
          </Group>
          {canChange && (
            <Group gap="xs">
              <Select
                size="xs"
                w={220}
                maw="100%"
                aria-label="Template"
                data={[
                  { value: NO_TEMPLATE, label: 'No template' },
                  ...(available.data?.items ?? []).map((t) => ({ value: t.id, label: t.name })),
                  // A template that is no longer available stays shown while the document has it.
                  ...(data.template && !available.data?.items.some((t) => t.id === data.template!.id)
                    ? [{ value: data.template.id, label: data.template.name }]
                    : []),
                ]}
                value={data.template?.id ?? NO_TEMPLATE}
                onChange={(value) => setTemplate.mutate(value === null || value === NO_TEMPLATE ? null : value)}
                allowDeselect={false}
                disabled={setTemplate.isPending}
              />
              {data.template && (
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<IconRefresh size={14} />}
                  loading={restart.isPending}
                  // A running extraction is not restarted; the button returns once it ends.
                  disabled={data.status === 'pending' || data.status === 'extracting'}
                  onClick={() => restart.mutate()}
                >
                  Extract again
                </Button>
              )}
            </Group>
          )}
        </Group>

        {data.template === null && (
          <Text size="sm" c="dimmed">
            This document has no template, so no fields are extracted.
          </Text>
        )}
        {data.status === 'failed' && data.error_message && (
          <Alert color="red" title="Extraction failed">
            {data.error_message}
          </Alert>
        )}
        {data.status === 'pending' && document.status !== 'indexed' && (
          <Text size="sm" c="dimmed">
            The fields are extracted once the document is indexed.
          </Text>
        )}

        {data.template !== null && specs.length > 0 && (
          <Table highlightOnHover aria-label="Extracted fields" horizontalSpacing="xs" style={{ overflowWrap: 'anywhere' }}>
            <Table.Tbody>
              {specs.map((spec) => (
                <FieldRow
                  key={spec.key}
                  documentId={document.id}
                  spec={spec}
                  value={values.get(spec.key)}
                  canChange={canChange}
                  onGoToPage={onGoToPage}
                  onSaved={update}
                />
              ))}
            </Table.Tbody>
          </Table>
        )}
      </Stack>
    </Paper>
  )
}

interface FieldRowProps {
  documentId: string
  spec: TemplateField
  value: DocumentFields['values'][number] | undefined
  canChange: boolean
  onGoToPage: (page: number, field?: string) => void
  onSaved: (data: DocumentFields) => void
}

function FieldRow({ documentId, spec, value, canChange, onGoToPage, onSaved }: FieldRowProps) {
  const [draft, setDraft] = useState<string | null>(null)
  const path = { params: { path: { document_id: documentId, key: spec.key } } }

  const save = useMutation({
    mutationFn: async (text: string | null) =>
      text === null
        ? unwrap(await api.DELETE('/api/v1/documents/{document_id}/extraction/values/{key}', path))
        : unwrap(
            await api.PUT('/api/v1/documents/{document_id}/extraction/values/{key}', { ...path, body: { value: text } }),
          ),
    onSuccess: (data) => {
      setDraft(null)
      onSaved(data)
    },
  })

  return (
    <Table.Tr>
      <Table.Th scope="row" w="30%">
        <Text size="sm" fw={500}>
          {spec.label}
        </Text>
      </Table.Th>
      <Table.Td colSpan={draft === null ? 1 : 2}>
        {draft === null ? (
          <Group gap="xs">
            <Text size="sm" c={value ? undefined : 'dimmed'}>
              {value?.value ?? '—'}
            </Text>
            {value?.manual && (
              <Badge size="xs" variant="light" color="grape">
                set by hand
              </Badge>
            )}
            {value?.page != null && (
              <Anchor size="xs" component="button" type="button" onClick={() => onGoToPage(value.page!, spec.key)}>
                page {value.page}
              </Anchor>
            )}
          </Group>
        ) : (
          <Stack gap={4}>
            <Group gap="xs" wrap="nowrap">
              {spec.type === 'choice' ? (
                <Select
                  size="xs"
                  miw={0}
                  aria-label={spec.label}
                  data={spec.choices}
                  value={draft === '' ? null : draft}
                  onChange={(choice) => setDraft(choice ?? '')}
                />
              ) : (
                <TextInput
                  size="xs"
                  miw={0}
                  aria-label={spec.label}
                  placeholder={spec.type === 'date' ? 'YYYY-MM-DD' : spec.type === 'number' ? '1234.56' : undefined}
                  value={draft}
                  onChange={(event) => setDraft(event.currentTarget.value)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter' && draft.trim() !== '') save.mutate(draft.trim())
                    if (event.key === 'Escape') setDraft(null)
                  }}
                  maxLength={1000}
                  autoFocus
                />
              )}
              <ActionIcon
                aria-label="Save"
                loading={save.isPending}
                disabled={draft.trim() === ''}
                onClick={() => save.mutate(draft.trim())}
              >
                <IconCheck size={14} />
              </ActionIcon>
              <ActionIcon aria-label="Cancel" variant="default" onClick={() => setDraft(null)}>
                <IconX size={14} />
              </ActionIcon>
            </Group>
            {save.isError && (
              <Text size="xs" c="red">
                {errorMessage(save.error)}
              </Text>
            )}
          </Stack>
        )}
      </Table.Td>
      {canChange && draft === null && (
        <Table.Td w={80}>
          <Group gap={4} wrap="nowrap" justify="flex-end">
            <Tooltip label="Correct">
              <ActionIcon variant="subtle" aria-label={`Correct ${spec.label}`} onClick={() => setDraft(value?.value ?? '')}>
                <IconPencil size={14} />
              </ActionIcon>
            </Tooltip>
            {value && (
              <Tooltip label="Clear">
                <ActionIcon
                  variant="subtle"
                  color="red"
                  aria-label={`Clear ${spec.label}`}
                  loading={save.isPending}
                  onClick={() => save.mutate(null)}
                >
                  <IconEraser size={14} />
                </ActionIcon>
              </Tooltip>
            )}
          </Group>
        </Table.Td>
      )}
    </Table.Tr>
  )
}
