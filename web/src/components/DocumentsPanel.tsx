import { ActionIcon, Alert, Anchor, Group, Pagination, Select, Stack, Table, Text, Tooltip } from '@mantine/core'
import { Dropzone, PDF_MIME_TYPE, type FileRejection } from '@mantine/dropzone'
import { modals } from '@mantine/modals'
import { notifications } from '@mantine/notifications'
import { IconFileTypePdf, IconTrash, IconUpload, IconX } from '@tabler/icons-react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { api, errorMessage, unwrap, type DocumentInfo, type Repository } from '../api/client'
import { queryKeys, statusPollInterval, useRepositoryTemplates } from '../api/queries'
import { useCurrentUser } from '../auth/useAuth'
import { canDeactivateDocument, canUpload } from '../auth/permissions'
import { formatBytes } from '../format'
import { documentViewerPath } from '../paths'
import { StatusBadge } from './StatusBadge'
import { TablePanel } from './TablePanel'

const PAGE_SIZE = 50

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' })

export function DocumentsPanel({ repository }: { repository: Repository }) {
  const user = useCurrentUser()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)

  const documents = useQuery({
    queryKey: queryKeys.documents(repository.id, page),
    queryFn: async () =>
      unwrap(
        await api.GET('/api/v1/repositories/{repository_id}/documents', {
          params: {
            path: { repository_id: repository.id },
            query: { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE },
          },
        }),
      ),
    // Follow the processing status until every listed document is indexed or failed (REQ-ING-2).
    refetchInterval: (query) => statusPollInterval(query.state.data?.items),
  })

  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: ['repositories', repository.id, 'documents'] })

  const deactivate = useMutation({
    mutationFn: async (document: DocumentInfo) =>
      unwrap(
        await api.POST('/api/v1/documents/{document_id}/deactivate', {
          params: { path: { document_id: document.id } },
        }),
      ),
    onSuccess: (_, document) => {
      notifications.show({ message: `"${document.name}" was deactivated.` })
      void refresh()
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  function confirmDeactivate(document: DocumentInfo) {
    modals.openConfirmModal({
      title: 'Deactivate document',
      children: (
        <Text size="sm">
          "{document.name}" will no longer be listed, downloaded or found by search. This cannot be undone in
          the application.
        </Text>
      ),
      labels: { confirm: 'Deactivate', cancel: 'Cancel' },
      confirmProps: { color: 'red' },
      onConfirm: () => deactivate.mutate(document),
    })
  }

  const totalPages = documents.data ? Math.ceil(documents.data.total / PAGE_SIZE) : 0

  return (
    <Stack>
      {canUpload(repository.role) && <UploadZone repository={repository} onUploaded={refresh} />}

      {documents.isError && <Alert color="red">{errorMessage(documents.error)}</Alert>}

      {documents.data && documents.data.items.length === 0 && <Text size="sm" c="dimmed">No documents yet.</Text>}

      {documents.data && documents.data.items.length > 0 && (
        <TablePanel label="Documents" minWidth={640}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th miw={160}>Name</Table.Th>
              <Table.Th miw={150}>Status</Table.Th>
              <Table.Th>Size</Table.Th>
              <Table.Th miw={168}>Uploaded</Table.Th>
              <Table.Th w={1} aria-label="Actions" />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {documents.data.items.map((document) => (
              <Table.Tr key={document.id}>
                <Table.Td>
                  <Anchor component={Link} to={documentViewerPath(document.id)} size="sm" fw={500}>
                    {document.name}
                  </Anchor>
                </Table.Td>
                <Table.Td>
                  <StatusBadge status={document.status} />
                </Table.Td>
                <Table.Td style={{ whiteSpace: 'nowrap' }}>{formatBytes(document.size_bytes)}</Table.Td>
                <Table.Td>
                  <Text size="sm">{dateFormat.format(new Date(document.uploaded_at))}</Text>
                  <Text size="xs" c="dimmed">
                    by {document.uploader.username}
                  </Text>
                </Table.Td>
                <Table.Td>
                  {canDeactivateDocument(repository.role, document, user.id) && (
                    <Tooltip label="Deactivate">
                      <ActionIcon
                        variant="subtle"
                        color="red"
                        aria-label={`Deactivate ${document.name}`}
                        onClick={() => confirmDeactivate(document)}
                      >
                        <IconTrash size={16} />
                      </ActionIcon>
                    </Tooltip>
                  )}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </TablePanel>
      )}

      {totalPages > 1 && <Pagination total={totalPages} value={page} onChange={setPage} />}
    </Stack>
  )
}

/** The template choice of an upload (REQ-EXT-5): the repository's default, none or a template. */
const DEFAULT_CHOICE = 'default'
const NO_TEMPLATE = 'none'

function UploadZone({ repository, onUploaded }: { repository: Repository; onUploaded: () => void }) {
  const repositoryId = repository.id
  const [uploading, setUploading] = useState(false)
  const [choice, setChoice] = useState(DEFAULT_CHOICE)
  const templates = useRepositoryTemplates(repositoryId)
  const defaultTemplate = templates.data?.items.find((t) => t.id === templates.data?.default_template_id)

  async function upload(files: File[]) {
    setUploading(true)
    // One request per file; the API validates each PDF by its content (ADR-0012).
    for (const file of files) {
      const body = new FormData()
      body.append('file', file, file.name)
      try {
        unwrap(
          await api.POST('/api/v1/repositories/{repository_id}/documents', {
            params: {
              path: { repository_id: repositoryId },
              query: choice === DEFAULT_CHOICE ? {} : { template: choice },
            },
            // The generated type describes the multipart field as a string; the browser sends the file.
            body: body as unknown as { file: string },
            bodySerializer: (value) => value as unknown as FormData,
          }),
        )
        notifications.show({ color: 'green', message: `"${file.name}" uploaded; processing starts shortly.` })
      } catch (error) {
        notifications.show({ color: 'red', title: file.name, message: errorMessage(error) })
      }
      onUploaded()
    }
    setUploading(false)
  }

  function reject(rejections: FileRejection[]) {
    for (const rejection of rejections) {
      notifications.show({
        color: 'red',
        title: rejection.file.name,
        message: 'Only PDF files can be uploaded.',
      })
    }
  }

  return (
    <Stack gap="xs">
      {templates.data && templates.data.items.length > 0 && (
        <Select
          maw={420}
          label="Extraction template"
          description="Its fields are extracted from the documents after indexing."
          data={[
            {
              value: DEFAULT_CHOICE,
              label: defaultTemplate ? `Repository default (${defaultTemplate.name})` : 'Repository default (none)',
            },
            ...templates.data.items.map((t) => ({ value: t.id, label: t.name })),
            { value: NO_TEMPLATE, label: 'No template' },
          ]}
          value={choice}
          onChange={(value) => setChoice(value ?? DEFAULT_CHOICE)}
          allowDeselect={false}
        />
      )}
      <Dropzone
        onDrop={(files) => void upload(files)}
        onReject={reject}
        accept={PDF_MIME_TYPE}
        loading={uploading}
        role="button"
        aria-label="Upload PDFs"
      >
        <Group justify="center" gap="sm" mih={76} ta={{ base: 'center', sm: 'left' }}>
          <Dropzone.Accept>
            <IconUpload size={32} stroke={1.5} />
          </Dropzone.Accept>
          <Dropzone.Reject>
            <IconX size={32} stroke={1.5} />
          </Dropzone.Reject>
          <Dropzone.Idle>
            <IconFileTypePdf size={32} stroke={1.5} color="var(--mantine-color-dimmed)" />
          </Dropzone.Idle>
          <div>
            <Text size="sm" fw={600}>Drop PDFs here or click to choose files</Text>
            <Text size="sm" c="dimmed">
              The server checks each file and its size; processing runs in the background.
            </Text>
          </div>
        </Group>
      </Dropzone>
    </Stack>
  )
}
