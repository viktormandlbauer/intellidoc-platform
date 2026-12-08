import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Loader,
  MultiSelect,
  Pagination,
  SegmentedControl,
  Stack,
  Text,
  TextInput,
  Textarea,
  Title,
} from '@mantine/core'
import {
  IconAlertTriangle,
  IconFileText,
  IconFilter,
  IconMessageQuestion,
  IconSearch,
} from '@tabler/icons-react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { Link } from 'react-router'
import { api, errorMessage, unwrap, type AnswerResponse, type SearchHit } from '../api/client'
import { useRepositories } from '../api/queries'
import { QueryBuilder } from '../components/QueryBuilder'
import { documentViewerPath } from '../paths'
import { describeFilter, newGroup, searchProblem, toApiFilter, type ApiFilter, type GroupBlock } from '../search/filter'

const PAGE_SIZE = 10
const MAX_TEXT = 500

type Mode = 'search' | 'ask'

export function FindPage() {
  const [mode, setMode] = useState<Mode>('search')
  const [repositoryIds, setRepositoryIds] = useState<string[]>([])
  const repositories = useRepositories()

  return (
    <Stack maw={900}>
      <Title order={2}>Search and ask</Title>
      <Group align="flex-end">
        <SegmentedControl
          value={mode}
          onChange={(value) => setMode(value as Mode)}
          data={[
            { value: 'search', label: 'Search' },
            { value: 'ask', label: 'Ask a question' },
          ]}
        />
        <MultiSelect
          flex={1}
          miw={240}
          label="Repositories"
          placeholder={repositoryIds.length === 0 ? 'All my repositories' : undefined}
          data={(repositories.data?.items ?? []).map((r) => ({ value: r.id, label: r.name }))}
          value={repositoryIds}
          onChange={setRepositoryIds}
          clearable
          searchable
        />
      </Group>
      {mode === 'search' ? (
        <SearchPanel repositoryIds={repositoryIds} />
      ) : (
        <AskPanel repositoryIds={repositoryIds} />
      )}
    </Stack>
  )
}

/** Left out, the API searches every repository the user may search (REQ-SRCH-1). */
function scope(repositoryIds: string[]): string[] | undefined {
  return repositoryIds.length > 0 ? repositoryIds : undefined
}

interface SubmittedSearch {
  query: string | null
  filter: ApiFilter | null
}

function SearchPanel({ repositoryIds }: { repositoryIds: string[] }) {
  const [input, setInput] = useState('')
  const [builderOpen, setBuilderOpen] = useState(false)
  const [builder, setBuilder] = useState<GroupBlock>(() => newGroup('and'))
  const [submitted, setSubmitted] = useState<SubmittedSearch | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [page, setPage] = useState(1)

  // The filter as it would be sent, recomputed on every change of the builder.
  const filter = useMemo(() => (builderOpen ? toApiFilter(builder) : null), [builderOpen, builder])

  const search = useQuery({
    queryKey: ['search', submitted, repositoryIds, page],
    enabled: submitted !== null,
    queryFn: async () =>
      unwrap(
        await api.POST('/api/v1/search', {
          body: {
            query: submitted!.query ?? undefined,
            filter: submitted!.filter ?? undefined,
            repository_ids: scope(repositoryIds),
            offset: (page - 1) * PAGE_SIZE,
            limit: PAGE_SIZE,
          },
        }),
      ),
  })

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = input.trim()
    const query = trimmed === '' ? null : trimmed
    const reason = searchProblem(query, filter)
    // An empty form is not an error worth showing; only an unusable filter is.
    setProblem(query === null && filter === null ? null : reason)
    if (reason !== null) return
    setPage(1)
    setSubmitted({ query, filter })
  }

  const totalPages = search.data ? Math.ceil(search.data.total / PAGE_SIZE) : 0

  return (
    <Stack>
      <form onSubmit={submit}>
        <Stack>
          <Group align="flex-end">
            <TextInput
              flex={1}
              label="Search"
              placeholder={
                builderOpen
                  ? 'Optional with a filter: ranks the documents the filter selects'
                  : 'Words, a phrase or an exact term such as a contract number'
              }
              value={input}
              onChange={(event) => setInput(event.currentTarget.value)}
              maxLength={MAX_TEXT}
              leftSection={<IconSearch size={16} />}
            />
            <Button
              variant={builderOpen ? 'light' : 'default'}
              leftSection={<IconFilter size={16} />}
              onClick={() => setBuilderOpen((open) => !open)}
              aria-expanded={builderOpen}
            >
              Filter
            </Button>
            <Button type="submit" loading={search.isFetching}>
              Search
            </Button>
          </Group>
          {/* The builder's state lives here, so closing and reopening it keeps the blocks. */}
          {builderOpen && (
            <Stack gap="xs">
              <QueryBuilder value={builder} onChange={setBuilder} />
              <Group justify="space-between" wrap="nowrap" align="flex-start">
                <Text size="sm" c="dimmed" data-testid="filter-preview">
                  {filter === null
                    ? 'Add terms to narrow the search. A term matches documents containing it as a phrase; AND also holds for terms on different pages.'
                    : `Only documents matching: ${describeFilter(filter)}`}
                </Text>
                <Button
                  size="compact-sm"
                  variant="subtle"
                  color="gray"
                  style={{ flexShrink: 0 }}
                  onClick={() => setBuilder(newGroup('and'))}
                >
                  Clear
                </Button>
              </Group>
            </Stack>
          )}
        </Stack>
      </form>

      {problem && <Alert color="orange">{problem}</Alert>}
      {search.isError && <Alert color="red">{errorMessage(search.error)}</Alert>}

      {search.data && (
        <>
          <Group justify="space-between">
            <Text size="sm" c="dimmed">
              {search.data.total === 1 ? '1 document' : `${search.data.total} documents`}
            </Text>
            {/* A search by filter only never runs the semantic part; that is not a fallback. */}
            {!search.data.semantic && submitted?.query != null && <KeywordOnlyBadge />}
          </Group>
          {search.data.items.map((hit) => (
            <SearchHitCard key={hit.document_id} hit={hit} />
          ))}
          {totalPages > 1 && <Pagination total={totalPages} value={page} onChange={setPage} />}
        </>
      )}
    </Stack>
  )
}

function KeywordOnlyBadge() {
  return (
    <Badge color="yellow" variant="light" leftSection={<IconAlertTriangle size={12} />}>
      Keyword matching only; semantic search is unavailable
    </Badge>
  )
}

function SearchHitCard({ hit }: { hit: SearchHit }) {
  return (
    <Card withBorder padding="md">
      <Group justify="space-between" wrap="nowrap" align="flex-start">
        <Stack gap={4}>
          <Anchor component={Link} to={documentViewerPath(hit.document_id, hit.page)} fw={600}>
            <Group gap={6} wrap="nowrap">
              <IconFileText size={18} />
              {hit.document_name}
            </Group>
          </Anchor>
          <Text size="xs" c="dimmed">
            {hit.repository_name} · page {hit.page}
          </Text>
        </Stack>
      </Group>
      {/* Document text is rendered as text, never as HTML (ADR-0013). */}
      <Text size="sm" mt="xs" style={{ whiteSpace: 'pre-wrap' }}>
        {hit.excerpt}
      </Text>
    </Card>
  )
}

function AskPanel({ repositoryIds }: { repositoryIds: string[] }) {
  const [question, setQuestion] = useState('')
  const ask = useMutation({
    mutationFn: async (text: string) =>
      unwrap(
        await api.POST('/api/v1/answers', {
          body: { question: text, repository_ids: scope(repositoryIds) },
        }),
      ),
  })

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = question.trim()
    if (trimmed !== '') ask.mutate(trimmed)
  }

  return (
    <Stack>
      <form onSubmit={submit}>
        <Stack>
          <Textarea
            label="Question"
            placeholder="Ask in German or English; the answer cites the pages it is based on"
            value={question}
            onChange={(event) => setQuestion(event.currentTarget.value)}
            maxLength={MAX_TEXT}
            autosize
            minRows={2}
          />
          <Group>
            <Button type="submit" loading={ask.isPending} leftSection={<IconMessageQuestion size={16} />}>
              Ask
            </Button>
            {ask.isPending && (
              <Group gap="xs">
                <Loader size="xs" />
                <Text size="sm" c="dimmed">
                  Generating the answer can take up to a minute.
                </Text>
              </Group>
            )}
          </Group>
        </Stack>
      </form>

      {ask.isError && <Alert color="red">{errorMessage(ask.error)}</Alert>}
      {ask.data && <AnswerCard answer={ask.data} />}
    </Stack>
  )
}

function AnswerCard({ answer }: { answer: AnswerResponse }) {
  return (
    <Card withBorder padding="md">
      <Stack>
        {!answer.semantic && <KeywordOnlyBadge />}
        {answer.answered ? (
          <Text style={{ whiteSpace: 'pre-wrap' }}>{answer.answer}</Text>
        ) : (
          <Alert color="gray" title="No answer">
            {answer.message ?? 'The documents you can access do not contain an answer to this question.'}
          </Alert>
        )}
        {answer.sources.length > 0 && (
          <Stack gap={4}>
            <Text size="sm" fw={600}>
              Sources
            </Text>
            {answer.sources.map((source) => (
              <Group key={source.number} gap="xs" wrap="nowrap">
                <Badge variant={source.cited ? 'filled' : 'outline'} size="sm" w={36}>
                  {source.number}
                </Badge>
                <Anchor component={Link} to={documentViewerPath(source.document_id, source.page)} size="sm">
                  {source.document_name}, page {source.page}
                </Anchor>
                <Text size="xs" c="dimmed">
                  {source.repository_name}
                  {source.cited ? '' : ' · not cited'}
                </Text>
              </Group>
            ))}
          </Stack>
        )}
      </Stack>
    </Card>
  )
}
