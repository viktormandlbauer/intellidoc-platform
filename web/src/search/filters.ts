import type { MatchKind, SearchFilters } from '../api/client'

export const MATCH_KINDS: readonly { value: MatchKind; label: string; description: string }[] = [
  { value: 'keyword', label: 'Keywords', description: 'Words of the query, also inflected forms' },
  { value: 'exact', label: 'Exact term', description: 'The query as a phrase, e.g. a contract number' },
  { value: 'semantic', label: 'Meaning', description: 'Match extracted field values for search and passage text for answers' },
]

/** What the filter panel edits; turned into the API's `filters` by `toApiFilters` (US-17). */
export interface FilterState {
  repositoryIds: string[]
  uploaderIds: string[]
  name: string
  /** First upload day, `YYYY-MM-DD` in local time, or empty. */
  uploadedFrom: string
  /** Last upload day (inclusive), `YYYY-MM-DD` in local time, or empty. */
  uploadedTo: string
  match: MatchKind[]
  /** Minimum similarity of a semantic match; 0 keeps the server's default. */
  minSimilarity: number
}

export const DEFAULT_FILTERS: FilterState = {
  repositoryIds: [],
  uploaderIds: [],
  name: '',
  uploadedFrom: '',
  uploadedTo: '',
  match: ['keyword', 'exact', 'semantic'],
  minSimilarity: 0,
}

/** Local midnight of a `YYYY-MM-DD` day, plus `days`, as an ISO time with time zone. */
function startOfDay(day: string, days = 0): string {
  const [year, month, date] = day.split('-').map(Number)
  return new Date(year, month - 1, date + days).toISOString()
}

export function dateRangeError(state: FilterState): string | null {
  if (state.uploadedFrom !== '' && state.uploadedTo !== '' && state.uploadedFrom > state.uploadedTo) {
    return 'The first day is after the last day.'
  }
  return null
}

/** The API's filters; the repository restriction is sent separately as `repository_ids`. */
export function toApiFilters(state: FilterState): SearchFilters {
  const filters: SearchFilters = { match: state.match }
  if (state.uploaderIds.length > 0) filters.uploader_ids = state.uploaderIds
  if (state.name.trim() !== '') filters.name = state.name.trim()
  if (state.uploadedFrom !== '') filters.uploaded_from = startOfDay(state.uploadedFrom)
  // The API's end is exclusive: the start of the day after the last day.
  if (state.uploadedTo !== '') filters.uploaded_before = startOfDay(state.uploadedTo, 1)
  if (state.minSimilarity > 0) filters.min_similarity = state.minSimilarity
  return filters
}

/** Left out, the API searches every repository the user may search (REQ-SRCH-1). */
export function repositoryScope(state: FilterState): string[] | undefined {
  return state.repositoryIds.length > 0 ? state.repositoryIds : undefined
}

export function activeFilterCount(state: FilterState): number {
  return [
    state.repositoryIds.length > 0,
    state.uploaderIds.length > 0,
    state.name.trim() !== '',
    state.uploadedFrom !== '' || state.uploadedTo !== '',
    state.match.length < MATCH_KINDS.length,
    state.minSimilarity > 0,
  ].filter(Boolean).length
}
