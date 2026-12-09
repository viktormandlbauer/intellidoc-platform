import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Collapse,
  Divider,
  Grid,
  Group,
  Pagination,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip,
  useMatches,
} from '@mantine/core'
import {
  IconAdjustmentsHorizontal,
  IconCheck,
  IconFileText,
  IconFilter,
  IconForms,
  IconPlus,
  IconQuote,
  IconSearch,
} from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, errorMessage, unwrap, type SearchHit } from '../api/client'
import { useContextDetails, useRepositories, useSearchableTemplates } from '../api/queries'
import { KeywordOnlyBadge } from '../components/AnswerCard'
import { AskPanel, ContextPanel, type FoundDocuments } from '../components/ContextPanel'
import { FieldFiltersPanel } from '../components/FieldFiltersPanel'
import { QueryBuilder } from '../components/QueryBuilder'
import { SearchFiltersPanel } from '../components/SearchFiltersPanel'
import { formatDate } from '../format'
import { documentViewerPath } from '../paths'
import { useToggleContextDocument, useToggleContextPassage } from '../search/contexts'
import { DEFAULT_FIELDS, activeFieldCount, toApiFields, type FieldState } from '../search/fields'
import { describeFilter, newGroup, searchProblem, toApiFilter, type ApiFilter, type GroupBlock } from '../search/filter'
import {
  DEFAULT_FILTERS,
  activeFilterCount,
  dateRangeError,
  repositoryScope,
  toApiFilters,
  type FilterState,
} from '../search/filters'

const PAGE_SIZE = 10
const MAX_TEXT = 500
const CONTEXT_PARAM = 'context'
const SEPARATOR = '1px solid var(--mantine-color-default-border)'

/**
 * The search and answer pipeline: 1 find candidates with filters, 2 collect whole documents or
 * single passages in a saved context, 3 have a conversation about that context, with answers
 * shown as they are written (US-17, US-18, ADR-0017, ADR-0020).
 */
export function FindPage() {
  const [params, setParams] = useSearchParams()
  const contextId = params.get(CONTEXT_PARAM)
  const context = useContextDetails(contextId)
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
  const [found, setFound] = useState<FoundDocuments | null>(null)
  // The three steps share one card: side by side from lg, stacked below, split by a line either way.
  const sideBySide = useMatches({ base: false, lg: true })

  function selectContext(id: string | null) {
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        if (id === null) next.delete(CONTEXT_PARAM)
        else next.set(CONTEXT_PARAM, id)
        return next
      },
      { replace: true },
    )
  }

  // A context that is gone (deleted elsewhere) is dropped from the URL.
  useEffect(() => {
    if (context.isError) selectContext(null)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [context.isError])

  return (
    <Stack>
      <Title order={2}>Search and ask</Title>
      <Card withBorder padding="md">
        <Grid gap="xl">
          <Grid.Col span={{ base: 12, lg: 7 }}>
            <SearchPanel
              filters={filters}
              onFiltersChange={setFilters}
              onFound={setFound}
              contextId={contextId}
              selectedIds={new Set(context.data?.documents.map((d) => d.id))}
              selectedPassageIds={new Set(context.data?.passages.map((p) => p.id))}
            />
          </Grid.Col>
          <Grid.Col span={{ base: 12, lg: 5 }} style={sideBySide ? { borderLeft: SEPARATOR } : undefined}>
            <Stack gap="lg" pl={sideBySide ? 'md' : undefined}>
              {!sideBySide && <Divider />}
              <ContextPanel
                context={context.data}
                contextId={contextId}
                loading={context.isLoading}
                onSelect={selectContext}
              />
              <Divider />
              <AskPanel
                // A new target starts a new conversation.
                key={contextId ?? 'filters'}
                context={context.data}
                repositoryIds={repositoryScope(filters)}
                filters={toApiFilters(filters)}
                filtered={activeFilterCount(filters) > 0}
                found={found}
              />
            </Stack>
          </Grid.Col>
        </Grid>
      </Card>
    </Stack>
  )
}

interface SearchPanelProps {
  filters: FilterState
  onFiltersChange: (filters: FilterState) => void
  /** Called with the current search and its number of hits, or null when no search is shown. */
  onFound: (found: FoundDocuments | null) => void
  contextId: string | null
  selectedIds: ReadonlySet<string>
  selectedPassageIds: ReadonlySet<string>
}

interface SubmittedSearch {
  query: string | null
  filter: ApiFilter | null
}

function SearchPanel({
  filters,
  onFiltersChange,
  onFound,
  contextId,
  selectedIds,
  selectedPassageIds,
}: SearchPanelProps) {
  const repositories = useRepositories()
  const [input, setInput] = useState('')
  const [builderOpen, setBuilderOpen] = useState(false)
  const [builder, setBuilder] = useState<GroupBlock>(() => newGroup('and'))
  const [submitted, setSubmitted] = useState<SubmittedSearch | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [page, setPage] = useState(1)
  const [showFilters, setShowFilters] = useState(false)
  const [knownUploaders, setKnownUploaders] = useState<Map<string, string>>(new Map())
  const [fields, setFields] = useState<FieldState>(DEFAULT_FIELDS)
  const [showFields, setShowFields] = useState(false)
  const templates = useSearchableTemplates(repositories.data?.items ?? [])
  const template = templates.find((t) => t.id === fields.templateId)
  const apiFields = useMemo(() => toApiFields(fields, template), [fields, template])
  const hasConditions = (apiFields.fields?.length ?? 0) > 0
  const toggle = useToggleContextDocument(contextId)
  const togglePassage = useToggleContextPassage(contextId)
  const rangeError = dateRangeError(filters)
  const apiFilters = useMemo(() => toApiFilters(filters), [filters])

  // The filter as it would be sent, recomputed on every change of the builder.
  const filter = useMemo(() => (builderOpen ? toApiFilter(builder) : null), [builderOpen, builder])

  // The search as it is sent, without the page; null while there is nothing to search for.
  const request = useMemo<FoundDocuments['request'] | null>(
    () =>
      submitted === null ||
      rangeError !== null ||
      // A search by field conditions only stops when they are removed (REQ-SRCH-10).
      (submitted.query === null && submitted.filter === null && !hasConditions)
        ? null
        : {
            query: submitted.query ?? undefined,
            filter: submitted.filter ?? undefined,
            repository_ids: repositoryScope(filters),
            filters: apiFilters,
            ...apiFields,
          },
    [submitted, rangeError, hasConditions, filters, apiFilters, apiFields],
  )

  const search = useQuery({
    queryKey: ['search', request, page],
    enabled: request !== null,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.POST('/api/v1/search', {
          body: { ...request!, offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE },
        }),
      ),
  })

  // The Ask panel answers from the documents found unless the user widens it (ADR-0017).
  // While the next result loads, the last one is kept: its request and total belong together.
  const settled = search.isPlaceholderData ? undefined : search.data
  useEffect(() => {
    if (request === null) onFound(null)
    else if (settled !== undefined) onFound({ request, total: settled.total })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [request, settled?.total, onFound])

  // Uploaders of every result so far stay selectable, also when a filter hides their hits. Updated
  // while rendering (guarded), so a new result needs no extra effect pass.
  const uploaderFacets = search.data?.facets.uploaders
  if (uploaderFacets?.some((f) => !knownUploaders.has(f.id))) {
    setKnownUploaders(new Map([...knownUploaders, ...uploaderFacets.map((f) => [f.id, f.name] as const)]))
  }

  function changeFilters(next: FilterState) {
    setPage(1)
    onFiltersChange(next)
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = input.trim()
    const query = trimmed === '' ? null : trimmed
    const reason = searchProblem(query, filter, hasConditions)
    // An empty form is not an error worth showing; only an unusable filter is.
    setProblem(query === null && filter === null && !hasConditions ? null : reason)
    if (reason !== null) return
    setPage(1)
    setSubmitted({ query, filter })
  }

  const totalPages = search.data ? Math.ceil(search.data.total / PAGE_SIZE) : 0
  const activeFilters = activeFilterCount(filters)
  const activeFields = activeFieldCount(fields)

  function changeFields(next: FieldState) {
    setPage(1)
    setFields(next)
  }

  return (
    <Stack>
      <Title order={4}>1 · Find candidates</Title>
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
            <Button type="submit" loading={search.isFetching}>
              Search
            </Button>
            <Button
              variant={builderOpen ? 'light' : 'default'}
              leftSection={<IconFilter size={16} />}
              onClick={() => setBuilderOpen((open) => !open)}
              aria-expanded={builderOpen}
            >
              Term filter
            </Button>
            <Button
              variant={showFilters ? 'light' : 'default'}
              leftSection={<IconAdjustmentsHorizontal size={16} />}
              onClick={() => setShowFilters((shown) => !shown)}
              aria-expanded={showFilters}
              rightSection={activeFilters > 0 ? <Badge size="xs" circle>{activeFilters}</Badge> : undefined}
            >
              Filters
            </Button>
            <Button
              variant={showFields ? 'light' : 'default'}
              leftSection={<IconForms size={16} />}
              onClick={() => setShowFields((shown) => !shown)}
              aria-expanded={showFields}
              rightSection={activeFields > 0 ? <Badge size="xs" circle>{activeFields}</Badge> : undefined}
            >
              Fields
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

      <Collapse expanded={showFilters}>
        <SearchFiltersPanel
          value={filters}
          onChange={changeFilters}
          repositories={repositories.data?.items ?? []}
          facets={search.data?.facets}
          knownUploaders={knownUploaders}
        />
      </Collapse>

      <Collapse expanded={showFields}>
        <FieldFiltersPanel
          value={fields}
          onChange={changeFields}
          templates={templates}
          facets={search.data?.facets.fields}
        />
      </Collapse>

      {problem && <Alert color="orange">{problem}</Alert>}
      {search.isError && <Alert color="red">{errorMessage(search.error)}</Alert>}

      {search.data && (
        <>
          <Group justify="space-between">
            <Text size="sm" c="dimmed">
              {search.data.total === 1 ? '1 document' : `${search.data.total} documents`}
              {contextId === null && search.data.total > 0 && ' · choose or create a context to collect candidates'}
            </Text>
            {/* A search by filter only never runs the semantic part; that is not a fallback. */}
            {!search.data.semantic && submitted?.query != null && <KeywordOnlyBadge />}
          </Group>
          {search.data.items.map((hit) => (
            <SearchHitCard
              key={hit.document_id}
              hit={hit}
              selected={selectedIds.has(hit.document_id)}
              passageSelected={hit.passage_id != null && selectedPassageIds.has(hit.passage_id)}
              canSelect={contextId !== null}
              busy={toggle.isPending && toggle.variables?.documentId === hit.document_id}
              passageBusy={togglePassage.isPending && togglePassage.variables?.passageId === hit.passage_id}
              onToggle={(selected) => toggle.mutate({ documentId: hit.document_id, selected })}
              onTogglePassage={(selected) =>
                hit.passage_id != null && togglePassage.mutate({ passageId: hit.passage_id, selected })
              }
            />
          ))}
          {totalPages > 1 && <Pagination total={totalPages} value={page} onChange={setPage} />}
        </>
      )}
    </Stack>
  )
}

interface SearchHitCardProps {
  hit: SearchHit
  /** The whole document is in the context. */
  selected: boolean
  /** The hit's passage is in the context on its own. */
  passageSelected: boolean
  canSelect: boolean
  busy: boolean
  passageBusy: boolean
  onToggle: (selected: boolean) => void
  onTogglePassage: (selected: boolean) => void
}

function SearchHitCard({
  hit,
  selected,
  passageSelected,
  canSelect,
  busy,
  passageBusy,
  onToggle,
  onTogglePassage,
}: SearchHitCardProps) {
  // A passage of a document that is in the context whole adds nothing, so it is not offered then.
  const canSelectPassage = canSelect && hit.passage_id != null && (!selected || passageSelected)
  return (
    <Card
      withBorder
      padding="sm"
      bg={selected || passageSelected ? 'var(--mantine-primary-color-light)' : undefined}
    >
      <Group justify="space-between" wrap="nowrap" align="flex-start">
        <Stack gap={4} style={{ minWidth: 0 }}>
          <Anchor component={Link} to={documentViewerPath(hit.document_id, hit.page)} fw={600}>
            <Group gap={6} wrap="nowrap">
              <IconFileText size={18} />
              {hit.document_name}
            </Group>
          </Anchor>
          <Text size="xs" c="dimmed">
            {hit.repository_name} · page {hit.page} · {hit.uploader.username} · {formatDate(hit.uploaded_at)}
          </Text>
        </Stack>
        {canSelect && (
          <Stack gap={4} style={{ flexShrink: 0 }}>
            <Tooltip label="Ask about every page of this document">
              <Button
                size="xs"
                variant={selected ? 'filled' : 'light'}
                leftSection={selected ? <IconCheck size={14} /> : <IconPlus size={14} />}
                loading={busy}
                onClick={() => onToggle(!selected)}
              >
                {selected ? 'Document in context' : 'Add document'}
              </Button>
            </Tooltip>
            {canSelectPassage && (
              <Tooltip label={`Ask about only the passage below (page ${hit.page})`}>
                <Button
                  size="xs"
                  variant={passageSelected ? 'filled' : 'default'}
                  leftSection={passageSelected ? <IconCheck size={14} /> : <IconQuote size={14} />}
                  loading={passageBusy}
                  onClick={() => onTogglePassage(!passageSelected)}
                >
                  {passageSelected ? 'Passage in context' : 'Add passage'}
                </Button>
              </Tooltip>
            )}
          </Stack>
        )}
      </Group>
      {hit.fields.length > 0 && (
        <Group gap={6} mt={6}>
          {hit.template_name && (
            <Badge size="sm" variant="light">
              {hit.template_name}
            </Badge>
          )}
          {hit.fields.map((field) => (
            <Badge key={field.key} size="sm" variant="default" tt="none" fw={400}>
              {field.label}: {field.value}
            </Badge>
          ))}
        </Group>
      )}
      {/* Document text is rendered as text, never as HTML (ADR-0013). */}
      <Text size="sm" mt="xs" style={{ whiteSpace: 'pre-wrap' }}>
        {hit.excerpt}
      </Text>
    </Card>
  )
}
