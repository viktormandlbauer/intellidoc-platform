import {
  Alert,
  Anchor,
  Badge,
  Box,
  Button,
  Collapse,
  Group,
  Pagination,
  Paper,
  Stack,
  Text,
  TextInput,
  Title,
  Tooltip,
} from '@mantine/core'
import {
  IconAdjustmentsHorizontal,
  IconCheck,
  IconFileSearch,
  IconFileText,
  IconFilter,
  IconForms,
  IconPlus,
  IconQuote,
  IconSearch,
} from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, errorMessage, unwrap, type SearchHit } from '../api/client'
import { useContextDetails, useRepositories, useSearchableTemplates } from '../api/queries'
import { KeywordOnlyBadge } from '../components/AnswerCard'
import { AskPanel, ContextPanel, type FoundDocuments } from '../components/ContextPanel'
import { FieldFiltersPanel } from '../components/FieldFiltersPanel'
import { QueryBuilder } from '../components/QueryBuilder'
import { SearchFiltersPanel } from '../components/SearchFiltersPanel'
import { StepTitle } from '../components/StepTitle'
import { formatDate } from '../format'
import { documentViewerPath } from '../paths'
import { useToggleContextDocument, useToggleContextPassage } from '../search/contexts'
import { activeFieldCount, toApiFields, type FieldState } from '../search/fields'
import { describeFilter, newGroup, searchProblem, toApiFilter, type GroupBlock } from '../search/filter'
import {
  activeFilterCount,
  dateRangeError,
  repositoryScope,
  toApiFilters,
  type FilterState,
} from '../search/filters'
import {
  PARAMS,
  builderFor,
  fieldsKey,
  readFields,
  readFieldsKey,
  readFilters,
  readPage,
  readQuery,
  readTerms,
  setOne,
  termsParam,
  writeFields,
  writeFilters,
} from '../search/url'
import classes from './FindPage.module.css'

const PAGE_SIZE = 10
const MAX_TEXT = 500
const CONTEXT_PARAM = 'context'

/**
 * The search and answer pipeline: 1 find candidates with filters, 2 collect whole documents or
 * single passages in a saved context, 3 have a conversation about that context, with answers
 * shown as they are written (US-17, US-18, ADR-0017, ADR-0020).
 */
export function FindPage() {
  const [params, setParams] = useSearchParams()
  const contextId = params.get(CONTEXT_PARAM)
  const context = useContextDetails(contextId)
  // The filters live in the URL; a change replaces the entry and starts at the first page.
  const filters = useMemo(() => readFilters(params), [params])
  const setFilters = useCallback(
    (next: FilterState) =>
      setParams(
        (previous) => {
          const updated = new URLSearchParams(previous)
          writeFilters(updated, next)
          updated.delete(PARAMS.page)
          return updated
        },
        { replace: true },
      ),
    [setParams],
  )
  const [found, setFound] = useState<FoundDocuments | null>(null)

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
      <div className={classes.workspace}>
        <Paper withBorder className={classes.pageSection}>
          <SearchPanel
            filters={filters}
            onFiltersChange={setFilters}
            onFound={setFound}
            contextId={contextId}
            selectedIds={new Set(context.data?.documents.map((d) => d.id))}
            selectedPassageIds={new Set(context.data?.passages.map((p) => p.id))}
          />
        </Paper>
        <Stack>
          <Paper withBorder className={classes.pageSection}>
            <ContextPanel
              context={context.data}
              contextId={contextId}
              loading={context.isLoading}
              onSelect={selectContext}
            />
          </Paper>
          <Paper withBorder className={classes.pageSection}>
            <AskPanel
              // A new target starts a new conversation.
              key={contextId ?? 'filters'}
              context={context.data}
              repositoryIds={repositoryScope(filters)}
              filters={toApiFilters(filters)}
              filtered={activeFilterCount(filters) > 0}
              found={found}
            />
          </Paper>
        </Stack>
      </div>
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

function SearchPanel({
  filters,
  onFiltersChange,
  onFound,
  contextId,
  selectedIds,
  selectedPassageIds,
}: SearchPanelProps) {
  const repositories = useRepositories()
  // What is searched comes from the URL (search/url.ts); what is being edited is kept here and
  // follows the URL when Back or Forward changes it.
  const [params, setParams] = useSearchParams()
  const query = readQuery(params)
  const termsValue = params.get(PARAMS.terms)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const submittedFilter = useMemo(() => readTerms(params), [termsValue])
  const page = readPage(params)
  const urlFieldsKey = readFieldsKey(params)

  const [input, setInput] = useState(query ?? '')
  const [builderOpen, setBuilderOpen] = useState(submittedFilter !== null)
  const [builder, setBuilder] = useState<GroupBlock>(() =>
    submittedFilter === null ? newGroup('and') : builderFor(submittedFilter),
  )
  const [problem, setProblem] = useState<string | null>(null)
  const [showFilters, setShowFilters] = useState(() => activeFilterCount(filters) > 0)
  const [knownUploaders, setKnownUploaders] = useState<Map<string, string>>(new Map())
  const [fields, setFields] = useState<FieldState>(() => readFields(params))
  const [showFields, setShowFields] = useState(() => fields.templateId !== null)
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

  // Back and Forward: the editors take the searched text, terms and fields of the new URL, unless
  // they already match it (as right after a search or an edit). Updated while rendering (guarded),
  // like the known uploaders below.
  const [seen, setSeen] = useState({ query, termsValue, urlFieldsKey })
  if (seen.query !== query || seen.termsValue !== termsValue || seen.urlFieldsKey !== urlFieldsKey) {
    setSeen({ query, termsValue, urlFieldsKey })
    if (seen.query !== query && input.trim() !== (query ?? '')) setInput(query ?? '')
    if (seen.termsValue !== termsValue && termsParam(filter) !== termsValue) {
      setBuilderOpen(submittedFilter !== null)
      if (submittedFilter !== null) setBuilder(builderFor(submittedFilter))
    }
    if (seen.urlFieldsKey !== urlFieldsKey && fieldsKey(fields) !== urlFieldsKey) setFields(readFields(params))
  }

  // The search as it is sent, without the page; null while there is nothing to search for.
  const request = useMemo<FoundDocuments['request'] | null>(
    () =>
      rangeError !== null ||
      // A search by field conditions only stops when they are removed (REQ-SRCH-10).
      (query === null && submittedFilter === null && !hasConditions)
        ? null
        : {
            query: query ?? undefined,
            filter: submittedFilter ?? undefined,
            repository_ids: repositoryScope(filters),
            filters: apiFilters,
            ...apiFields,
          },
    [query, submittedFilter, rangeError, hasConditions, filters, apiFilters, apiFields],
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
    onFiltersChange(next)
  }

  /** A new search or page is a new history entry, so Back returns to the one before. */
  function navigate(change: (next: URLSearchParams) => void) {
    const next = new URLSearchParams(params)
    change(next)
    if (next.toString() !== params.toString()) setParams(next)
  }

  function setPage(newPage: number) {
    navigate((next) => setOne(next, PARAMS.page, newPage > 1 ? String(newPage) : null))
  }

  function submit(event: React.FormEvent) {
    event.preventDefault()
    const trimmed = input.trim()
    const text = trimmed === '' ? null : trimmed
    const reason = searchProblem(text, filter, hasConditions)
    // An empty form is not an error worth showing; only an unusable filter is.
    setProblem(text === null && filter === null && !hasConditions ? null : reason)
    if (reason !== null) return
    navigate((next) => {
      setOne(next, PARAMS.query, text)
      setOne(next, PARAMS.terms, termsParam(filter))
      next.delete(PARAMS.page)
    })
  }

  const totalPages = search.data ? Math.ceil(search.data.total / PAGE_SIZE) : 0
  const activeFilters = activeFilterCount(filters)
  const activeFields = activeFieldCount(fields)

  // Field edits replace the entry, like the other filters; incomplete conditions stay out of it.
  function changeFields(next: FieldState) {
    setFields(next)
    setParams(
      (previous) => {
        const updated = new URLSearchParams(previous)
        writeFields(updated, next)
        if (updated.toString() !== previous.toString()) updated.delete(PARAMS.page)
        return updated
      },
      { replace: true },
    )
  }

  return (
    <Stack gap="sm" className={classes.search}>
      <StepTitle step={1}>Find candidates</StepTitle>
      <form onSubmit={submit}>
        <Stack gap="sm">
          {/* The text gets the whole row with its button; the panels open from the row below. */}
          <Group align="flex-end" wrap="nowrap" gap="xs">
            <TextInput
              flex={1}
              miw={0}
              label="Search"
              placeholder={builderOpen ? 'Optional keywords' : 'Word or phrase'}
              value={input}
              onChange={(event) => setInput(event.currentTarget.value)}
              maxLength={MAX_TEXT}
              leftSection={<IconSearch size={16} />}
            />
            <Button type="submit" loading={search.isFetching} style={{ flexShrink: 0 }}>
              Search
            </Button>
          </Group>
          <Group gap={8} className={classes.tools}>
            <Button
              size="xs"
              variant={builderOpen ? 'light' : 'default'}
              leftSection={<IconFilter size={14} />}
              onClick={() => setBuilderOpen((open) => !open)}
              aria-expanded={builderOpen}
            >
              Term filter
            </Button>
            <Button
              size="xs"
              variant={showFilters ? 'light' : 'default'}
              leftSection={<IconAdjustmentsHorizontal size={14} />}
              onClick={() => setShowFilters((shown) => !shown)}
              aria-expanded={showFilters}
              rightSection={activeFilters > 0 ? <Badge size="xs" circle>{activeFilters}</Badge> : undefined}
            >
              Filters
            </Button>
            <Button
              size="xs"
              variant={showFields ? 'light' : 'default'}
              leftSection={<IconForms size={14} />}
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

      {request === null && !problem && !builderOpen && !showFilters && !showFields && (
        <Stack className={classes.empty} align="center" justify="center" gap="xs">
          <IconFileSearch size={42} stroke={1.3} aria-hidden />
          <Text size="sm" maw={320}>
            Search by keyword or meaning, then add documents or passages to a context.
          </Text>
        </Stack>
      )}

      {search.data && (
        <Stack gap="xs" className={classes.results}>
          <Group justify="space-between">
            <Text size="sm" c="dimmed">
              {search.data.total === 1 ? '1 document' : `${search.data.total} documents`}
              {contextId === null && search.data.total > 0 && ' · choose or create a context to collect candidates'}
            </Text>
            {/* A search by filter only never runs the semantic part; that is not a fallback. */}
            {!search.data.semantic && query !== null && <KeywordOnlyBadge />}
          </Group>
          <Stack gap={4}>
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
          </Stack>
          {totalPages > 1 && <Pagination total={totalPages} value={page} onChange={setPage} />}
        </Stack>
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
    <Box component="article" className={classes.hit} mod={{ selected: selected || passageSelected }}>
      <Group className={classes.hitHeader} justify="space-between" wrap="nowrap" align="flex-start" gap="sm">
        <Stack gap={4} style={{ minWidth: 0 }}>
          <Anchor component={Link} to={documentViewerPath(hit.document_id, hit.page)} fw={600}>
            <Group className={classes.hitTitle} gap={6} wrap="nowrap">
              <IconFileText size={18} />
              {hit.document_name}
            </Group>
          </Anchor>
          <Text size="xs" c="dimmed">
            {hit.repository_name} · page {hit.page} · {hit.uploader.username} · {formatDate(hit.uploaded_at)}
          </Text>
        </Stack>
        {canSelect && (
          <Stack gap={4} className={classes.hitActions} style={{ flexShrink: 0 }}>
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
            <Badge size="sm" variant="default" tt="none">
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
    </Box>
  )
}
