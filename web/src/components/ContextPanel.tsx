import {
  ActionIcon,
  Alert,
  Anchor,
  Badge,
  Button,
  Group,
  Loader,
  Select,
  Stack,
  Text,
  TextInput,
  Textarea,
  Title,
  Tooltip,
} from '@mantine/core'
import { modals } from '@mantine/modals'
import { IconFileText, IconMessageQuestion, IconPlus, IconTrash, IconX } from '@tabler/icons-react'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  api,
  errorMessage,
  unwrap,
  type AnswerResponse,
  type Context,
  type SearchFilters,
} from '../api/client'
import { useContexts } from '../api/queries'
import { documentViewerPath } from '../paths'
import { useCreateContext, useDeleteContext, useToggleContextDocument } from '../search/contexts'
import { AnswerCard } from './AnswerCard'
import { StatusBadge } from './StatusBadge'

const MAX_QUESTION = 500

interface ContextPanelProps {
  context: Context | undefined
  contextId: string | null
  loading: boolean
  onSelect: (contextId: string | null) => void
}

/** Step 2: the saved context the user collects candidate documents in (US-18). Renders no card of its own. */
export function ContextPanel({ context, contextId, loading, onSelect }: ContextPanelProps) {
  const contexts = useContexts()
  const [newName, setNewName] = useState('')
  const create = useCreateContext((created) => {
    setNewName('')
    onSelect(created.id)
  })
  const remove = useDeleteContext(() => onSelect(null))
  const toggle = useToggleContextDocument(contextId)

  function submitNew(event: React.FormEvent) {
    event.preventDefault()
    const name = newName.trim()
    if (name !== '') create.mutate({ name })
  }

  function confirmDelete(target: Context) {
    modals.openConfirmModal({
      title: 'Delete context',
      children: (
        <Text size="sm">
          Delete "{target.name}"? Only the selection is deleted; the documents stay where they are.
        </Text>
      ),
      labels: { confirm: 'Delete', cancel: 'Cancel' },
      confirmProps: { color: 'red' },
      onConfirm: () => remove.mutate(target.id),
    })
  }

  return (
    <Stack gap="sm">
      <Title order={4}>2 · Context</Title>
      <Group align="flex-end" wrap="nowrap">
        <Select
          flex={1}
          label="Active context"
          placeholder={contexts.data?.items.length ? 'Choose a context' : 'No contexts yet'}
          data={(contexts.data?.items ?? []).map((c) => ({
            value: c.id,
            label: `${c.name} (${c.document_count})`,
          }))}
          value={contextId}
          onChange={onSelect}
          clearable
          searchable
        />
        {context && (
          <Tooltip label="Delete this context">
            <ActionIcon variant="subtle" color="red" size="lg" onClick={() => confirmDelete(context)}>
              <IconTrash size={18} />
            </ActionIcon>
          </Tooltip>
        )}
      </Group>
      <form onSubmit={submitNew}>
        <Group align="flex-end" wrap="nowrap">
          <TextInput
            flex={1}
            label="New context"
            placeholder="e.g. Framework contracts 2024"
            value={newName}
            onChange={(event) => setNewName(event.currentTarget.value)}
            maxLength={100}
          />
          <Button type="submit" variant="light" leftSection={<IconPlus size={16} />} loading={create.isPending}>
            Create
          </Button>
        </Group>
      </form>

      {loading && <Loader size="sm" />}
      {context && (
        <Stack gap={6}>
          <Text size="sm" c="dimmed">
            {context.documents.length === 0
              ? 'No documents yet. Add candidates from the search results.'
              : `${context.documents.length} of at most 100 documents`}
          </Text>
          {context.unavailable_count > 0 && (
            <Alert color="yellow" p="xs">
              {context.unavailable_count === 1
                ? '1 selected document is no longer available to you and is not used.'
                : `${context.unavailable_count} selected documents are no longer available to you and are not used.`}
            </Alert>
          )}
          {context.documents.map((document) => (
            <Group key={document.id} justify="space-between" wrap="nowrap" gap="xs">
              <Stack gap={0} style={{ minWidth: 0 }}>
                <Anchor component={Link} to={documentViewerPath(document.id)} size="sm" truncate>
                  <Group gap={4} wrap="nowrap">
                    <IconFileText size={14} />
                    {document.name}
                  </Group>
                </Anchor>
                <Text size="xs" c="dimmed" truncate>
                  {document.repository_name} · {document.uploader.username}
                </Text>
              </Stack>
              <Group gap={4} wrap="nowrap">
                {document.status !== 'indexed' && <StatusBadge status={document.status} />}
                <Tooltip label="Remove from context">
                  <ActionIcon
                    variant="subtle"
                    color="gray"
                    onClick={() => toggle.mutate({ documentId: document.id, selected: false })}
                  >
                    <IconX size={16} />
                  </ActionIcon>
                </Tooltip>
              </Group>
            </Group>
          ))}
        </Stack>
      )}
    </Stack>
  )
}

interface AskPanelProps {
  context: Context | undefined
  /** Used when no context is active: the question is answered from the filtered search. */
  repositoryIds: string[] | undefined
  filters: SearchFilters
}

interface Asked {
  id: number
  question: string
  target: string
  answer: AnswerResponse
}

/** Step 3: independent questions about the active context, or about the filtered documents. */
export function AskPanel({ context, repositoryIds, filters }: AskPanelProps) {
  const [question, setQuestion] = useState('')
  const [history, setHistory] = useState<Asked[]>([])
  const target = context ? `context "${context.name}"` : 'all documents matching the filters'

  const ask = useMutation({
    mutationFn: async (text: string) =>
      context
        ? unwrap(
            await api.POST('/api/v1/contexts/{context_id}/answers', {
              params: { path: { context_id: context.id } },
              body: { question: text },
            }),
          )
        : unwrap(await api.POST('/api/v1/answers', { body: { question: text, repository_ids: repositoryIds, filters } })),
    onSuccess: (answer, text) => {
      setHistory((previous) => [{ id: Date.now(), question: text, target, answer }, ...previous])
      setQuestion('')
    },
  })

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = question.trim()
    if (trimmed !== '') ask.mutate(trimmed)
  }

  return (
    <Stack gap="sm">
      <Title order={4}>3 · Ask</Title>
      <Text size="sm" c="dimmed">
        Asking about <b>{target}</b>. Each question is answered on its own, with the pages it is based on.
      </Text>
      <form onSubmit={submit}>
        <Stack gap="xs">
          <Textarea
            placeholder="Ask in German or English"
            value={question}
            onChange={(event) => setQuestion(event.currentTarget.value)}
            maxLength={MAX_QUESTION}
            rows={3}
            disabled={context !== undefined && context.documents.length === 0}
          />
          <Group>
            <Button type="submit" loading={ask.isPending} leftSection={<IconMessageQuestion size={16} />}>
              Ask
            </Button>
            {ask.isPending && (
              <Text size="sm" c="dimmed">
                Generating the answer can take up to a minute.
              </Text>
            )}
          </Group>
        </Stack>
      </form>
      {ask.isError && <Alert color="red">{errorMessage(ask.error)}</Alert>}
      {history.map((entry) => (
        <Stack key={entry.id} gap={4}>
          <Badge variant="light" color="gray" size="sm">
            {entry.target}
          </Badge>
          <AnswerCard question={entry.question} answer={entry.answer} />
        </Stack>
      ))}
    </Stack>
  )
}
