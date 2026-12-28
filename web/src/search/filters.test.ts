import { describe, expect, it } from 'vitest'
import { DEFAULT_FILTERS, activeFilterCount, dateRangeError, repositoryScope, toApiFilters } from './filters'

describe('toApiFilters', () => {
  it('sends only the match kinds by default', () => {
    expect(toApiFilters(DEFAULT_FILTERS)).toEqual({ match: ['keyword', 'exact', 'semantic'] })
    expect(repositoryScope(DEFAULT_FILTERS)).toBeUndefined()
    expect(activeFilterCount(DEFAULT_FILTERS)).toBe(0)
  })

  it('turns the inclusive day range into local midnights with an exclusive end', () => {
    const filters = toApiFilters({ ...DEFAULT_FILTERS, uploadedFrom: '2026-03-01', uploadedTo: '2026-03-31' })

    expect(filters.uploaded_from).toBe(new Date(2026, 2, 1).toISOString())
    expect(filters.uploaded_before).toBe(new Date(2026, 3, 1).toISOString())
  })

  it('trims the name and leaves out the default similarity', () => {
    const state = { ...DEFAULT_FILTERS, name: '  Vertrag ', uploaderIds: ['u1'], minSimilarity: 0.7 }

    expect(toApiFilters(state)).toEqual({
      match: ['keyword', 'exact', 'semantic'],
      name: 'Vertrag',
      uploader_ids: ['u1'],
      min_similarity: 0.7,
    })
    expect(activeFilterCount(state)).toBe(3)
  })

  it('reports a reversed day range', () => {
    expect(dateRangeError({ ...DEFAULT_FILTERS, uploadedFrom: '2026-04-02', uploadedTo: '2026-04-01' })).not.toBeNull()
    expect(dateRangeError({ ...DEFAULT_FILTERS, uploadedFrom: '2026-04-01', uploadedTo: '2026-04-01' })).toBeNull()
  })
})
