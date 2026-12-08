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
  useMatches,
} from '@mantine/core'
import { IconAdjustmentsHorizontal, IconCheck, IconFileText, IconPlus, IconSearch } from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { api, errorMessage, unwrap, type SearchHit } from '../api/client'
import { useContextDetails, useRepositories } from '../api/queries'
import { KeywordOnlyBadge } from '../components/AnswerCard'
import { AskPanel, ContextPanel } from '../components/ContextPanel'
import { SearchFiltersPanel } from '../components/SearchFiltersPanel'
import { formatDate } from '../format'
import { documentViewerPath } from '../paths'
import { useToggleContextDocument } from '../search/contexts'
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
 * The search and answer pipeline: 1 find candidates with filters, 2 collect them in a saved
 * context, 3 ask questions about that context (US-17, US-18, ADR-0017).
 */
export function FindPage() {
  const [params, setParams] = useSearchParams()
  const contextId = params.get(CONTEXT_PARAM)
  const context = useContextDetails(contextId)
  const [filters, setFilters] = useState<FilterState>(DEFAULT_FILTERS)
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
              contextId={contextId}
              selectedIds={new Set(context.data?.documents.map((d) => d.id))}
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
                context={context.data}
                repositoryIds={repositoryScope(filters)}
                filters={toApiFilters(filters)}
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
  contextId: string | null
  selectedIds: ReadonlySet<string>
}

function SearchPanel({ filters, onFiltersChange, contextId, selectedIds }: SearchPanelProps) {
  const repositories = useRepositories()
  const [input, setInput] = useState('')
  const [query, setQuery] = useState<string | null>(null)
  const [page, setPage] = useState(1)
  const [showFilters, setShowFilters] = useState(false)
  const [knownUploaders, setKnownUploaders] = useState<Map<string, string>>(new Map())
  const toggle = useToggleContextDocument(contextId)
  const rangeError = dateRangeError(filters)
  const apiFilters = useMemo(() => toApiFilters(filters), [filters])

  const search = useQuery({
    queryKey: ['search', query, filters, page],
    enabled: query !== null && rangeError === null,
    placeholderData: keepPreviousData,
    queryFn: async () =>
      unwrap(
        await api.POST('/api/v1/search', {
          body: {
            query: query!,
            repository_ids: repositoryScope(filters),
            filters: apiFilters,
            offset: (page - 1) * PAGE_SIZE,
            limit: PAGE_SIZE,
          },
        }),
      ),
  })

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
    if (trimmed === '') return
    setPage(1)
    setQuery(trimmed)
  }

  const totalPages = search.data ? Math.ceil(search.data.total / PAGE_SIZE) : 0
  const activeFilters = activeFilterCount(filters)

  return (
    <Stack>
      <Title order={4}>1 · Find candidates</Title>
      <form onSubmit={submit}>
        <Group align="flex-end">
          <TextInput
            flex={1}
            label="Search"
            placeholder="Words, a phrase or an exact term such as a contract number"
            value={input}
            onChange={(event) => setInput(event.currentTarget.value)}
            maxLength={MAX_TEXT}
            leftSection={<IconSearch size={16} />}
          />
          <Button type="submit" loading={search.isFetching}>
            Search
          </Button>
          <Button
            variant={showFilters ? 'light' : 'default'}
            leftSection={<IconAdjustmentsHorizontal size={16} />}
            onClick={() => setShowFilters((shown) => !shown)}
            rightSection={activeFilters > 0 ? <Badge size="xs" circle>{activeFilters}</Badge> : undefined}
          >
            Filters
          </Button>
        </Group>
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

      {search.isError && <Alert color="red">{errorMessage(search.error)}</Alert>}

      {search.data && (
        <>
          <Group justify="space-between">
            <Text size="sm" c="dimmed">
              {search.data.total === 1 ? '1 document' : `${search.data.total} documents`}
              {contextId === null && search.data.total > 0 && ' · choose or create a context to collect candidates'}
            </Text>
            {!search.data.semantic && <KeywordOnlyBadge />}
          </Group>
          {search.data.items.map((hit) => (
            <SearchHitCard
              key={hit.document_id}
              hit={hit}
              selected={selectedIds.has(hit.document_id)}
              canSelect={contextId !== null}
              busy={toggle.isPending && toggle.variables?.documentId === hit.document_id}
              onToggle={(selected) => toggle.mutate({ documentId: hit.document_id, selected })}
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
  selected: boolean
  canSelect: boolean
  busy: boolean
  onToggle: (selected: boolean) => void
}

function SearchHitCard({ hit, selected, canSelect, busy, onToggle }: SearchHitCardProps) {
  return (
    <Card withBorder padding="sm" bg={selected ? 'var(--mantine-primary-color-light)' : undefined}>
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
          <Button
            size="xs"
            variant={selected ? 'filled' : 'light'}
            leftSection={selected ? <IconCheck size={14} /> : <IconPlus size={14} />}
            loading={busy}
            onClick={() => onToggle(!selected)}
          >
            {selected ? 'In context' : 'Add to context'}
          </Button>
        )}
      </Group>
      {/* Document text is rendered as text, never as HTML (ADR-0013). */}
      <Text size="sm" mt="xs" style={{ whiteSpace: 'pre-wrap' }}>
        {hit.excerpt}
      </Text>
    </Card>
  )
}
