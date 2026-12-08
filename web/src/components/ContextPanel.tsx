import {
  ActionIcon,
  Alert,
  Anchor,
  Button,
  Card,
  Group,
  Loader,
  Select,
  Stack,
  Switch,
  Text,
  TextInput,
  Textarea,
  Title,
  Tooltip,
} from '@mantine/core'
import { modals } from '@mantine/modals'
import {
  IconFileText,
  IconMessageQuestion,
  IconPlus,
  IconQuote,
  IconRefresh,
  IconTrash,
  IconX,
} from '@tabler/icons-react'
import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { api, errorMessage, unwrap, type Context, type SearchFilters } from '../api/client'
import { useContexts } from '../api/queries'
import { readAnswerStream, type AnswerStart } from '../api/stream'
import { documentViewerPath } from '../paths'
import {
  useCreateContext,
  useDeleteContext,
  useToggleContextDocument,
  useToggleContextPassage,
} from '../search/contexts'
import { historyOf, type Exchange } from '../search/conversation'
import { AnswerCard } from './AnswerCard'
import { StatusBadge } from './StatusBadge'

const MAX_QUESTION = 500

interface ContextPanelProps {
  context: Context | undefined
  contextId: string | null
  loading: boolean
  onSelect: (contextId: string | null) => void
}

/** Step 2: the saved context the user collects documents and single passages in (US-18). Renders no card of its own. */
export function ContextPanel({ context, contextId, loading, onSelect }: ContextPanelProps) {
  const contexts = useContexts()
  const [newName, setNewName] = useState('')
  const create = useCreateContext((created) => {
    setNewName('')
    onSelect(created.id)
  })
  const remove = useDeleteContext(() => onSelect(null))
  const toggle = useToggleContextDocument(contextId)
  const togglePassage = useToggleContextPassage(contextId)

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
            label: `${c.name} (${c.document_count + c.passage_count})`,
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
            {context.documents.length === 0 && context.passages.length === 0
              ? 'Nothing selected yet. Add documents or single passages from the search results.'
              : `${countLabel(context.documents.length, 'document')} · ${countLabel(context.passages.length, 'passage')}`}
          </Text>
          {context.unavailable_count > 0 && (
            <Alert color="yellow" p="xs">
              {context.unavailable_count === 1
                ? '1 selected document or passage is no longer available to you and is not used.'
                : `${context.unavailable_count} selected documents or passages are no longer available to you and are not used.`}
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
          {context.passages.map((passage) => (
            <Group key={passage.id} justify="space-between" wrap="nowrap" gap="xs" align="flex-start">
              <Stack gap={2} style={{ minWidth: 0 }}>
                <Anchor
                  component={Link}
                  to={documentViewerPath(passage.document_id, passage.page)}
                  size="sm"
                  truncate
                >
                  <Group gap={4} wrap="nowrap">
                    <IconQuote size={14} />
                    {passage.document_name}, page {passage.page}
                  </Group>
                </Anchor>
                {/* Document text is rendered as text, never as HTML (ADR-0013). */}
                <Text size="xs" c="dimmed" lineClamp={2}>
                  {passage.text}
                </Text>
              </Stack>
              <Tooltip label="Remove passage from context">
                <ActionIcon
                  variant="subtle"
                  color="gray"
                  onClick={() => togglePassage.mutate({ passageId: passage.id, selected: false })}
                >
                  <IconX size={16} />
                </ActionIcon>
              </Tooltip>
            </Group>
          ))}
        </Stack>
      )}
    </Stack>
  )
}

function countLabel(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

interface AskPanelProps {
  context: Context | undefined
  /** Used when no context is active: the question is answered from the filtered search. */
  repositoryIds: string[] | undefined
  filters: SearchFilters
}

/** The exchange being answered: what has arrived of it so far. */
interface Pending {
  id: number
  question: string
  start?: AnswerStart
  text: string
}

/**
 * Step 3: a conversation about the active context, or about the filtered documents. Answers are
 * shown while they are written (ADR-0020); a follow-up sends the last turns, so the API can resolve
 * what "it" or "the second one" means (REQ-ANS-6). The parent remounts it for a new target.
 */
export function AskPanel({ context, repositoryIds, filters }: AskPanelProps) {
  const [question, setQuestion] = useState('')
  const [exchanges, setExchanges] = useState<Exchange[]>([])
  const [pending, setPending] = useState<Pending | null>(null)
  const [followUp, setFollowUp] = useState(true)
  const abort = useRef<AbortController | null>(null)
  const target = context ? `context "${context.name}"` : 'all documents matching the filters'
  const empty = context !== undefined && context.documents.length === 0 && context.passages.length === 0
  const history = followUp ? historyOf(exchanges) : []

  // A request still running when the panel goes away is stopped.
  useEffect(() => () => abort.current?.abort(), [])

  async function ask(text: string) {
    const id = Date.now()
    const controller = new AbortController()
    abort.current = controller
    setPending({ id, question: text, text: '' })
    setQuestion('')
    const body = { question: text, history }
    try {
      const result = context
        ? await api.POST('/api/v1/contexts/{context_id}/answers/stream', {
            params: { path: { context_id: context.id } },
            body,
            parseAs: 'stream',
            signal: controller.signal,
          })
        : await api.POST('/api/v1/answers/stream', {
            body: { ...body, repository_ids: repositoryIds, filters },
            parseAs: 'stream',
            signal: controller.signal,
          })
      const stream = unwrap(result) as ReadableStream<Uint8Array> | null
      if (stream === null) throw new Error('The answer stream is empty.')
      const answer = await readAnswerStream(stream, {
        onStart: (start) => setPending((current) => (current?.id === id ? { ...current, start } : current)),
        onDelta: (piece) =>
          setPending((current) => (current?.id === id ? { ...current, text: current.text + piece } : current)),
      })
      setExchanges((previous) => [...previous, { id, question: text, answer }])
    } catch (error) {
      if (controller.signal.aborted) return
      setExchanges((previous) => [...previous, { id, question: text, error: errorMessage(error) }])
    } finally {
      if (abort.current === controller) abort.current = null
      setPending((current) => (current?.id === id ? null : current))
    }
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = question.trim()
    if (trimmed !== '' && pending === null) void ask(trimmed)
  }

  function restart() {
    abort.current?.abort()
    setPending(null)
    setExchanges([])
  }

  return (
    <Stack gap="sm">
      <Group justify="space-between" wrap="nowrap">
        <Title order={4}>3 · Ask</Title>
        {(exchanges.length > 0 || pending !== null) && (
          <Button size="compact-sm" variant="subtle" leftSection={<IconRefresh size={14} />} onClick={restart}>
            New conversation
          </Button>
        )}
      </Group>
      <Text size="sm" c="dimmed">
        Asking about <b>{target}</b>. Every answer names the pages it is based on.
      </Text>

      {exchanges.map((exchange) => (
        <Stack key={exchange.id} gap={4}>
          {exchange.answer ? (
            <AnswerCard question={exchange.question} answer={exchange.answer} />
          ) : (
            <Card withBorder padding="md">
              <Stack gap="xs">
                <Text fw={600} style={{ whiteSpace: 'pre-wrap' }}>
                  {exchange.question}
                </Text>
                <Alert color="red">{exchange.error}</Alert>
              </Stack>
            </Card>
          )}
        </Stack>
      ))}
      {pending && (
        <AnswerCard
          question={pending.question}
          streaming={{ text: pending.text, start: pending.start }}
        />
      )}

      <form onSubmit={submit}>
        <Stack gap="xs">
          <Textarea
            placeholder={
              exchanges.length > 0 && followUp
                ? 'Ask a follow-up question, e.g. "And what about the notice period?"'
                : 'Ask in German or English'
            }
            value={question}
            onChange={(event) => setQuestion(event.currentTarget.value)}
            onKeyDown={(event) => {
              // Enter sends, Shift+Enter adds a line.
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault()
                event.currentTarget.form?.requestSubmit()
              }
            }}
            maxLength={MAX_QUESTION}
            autosize
            minRows={2}
            maxRows={6}
            disabled={empty}
          />
          <Group justify="space-between">
            <Button
              type="submit"
              loading={pending !== null}
              disabled={empty}
              leftSection={<IconMessageQuestion size={16} />}
            >
              Ask
            </Button>
            {exchanges.length > 0 && (
              <Tooltip label="Off: the question is answered on its own, without the earlier questions">
                <Switch
                  size="sm"
                  label="Follow-up to this conversation"
                  checked={followUp}
                  onChange={(event) => setFollowUp(event.currentTarget.checked)}
                />
              </Tooltip>
            )}
          </Group>
        </Stack>
      </form>
    </Stack>
  )
}
