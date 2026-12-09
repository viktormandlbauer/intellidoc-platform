import type { FieldOperator, MatchKind } from '../api/client'
import type { ConditionDraft } from '../extraction/fields'
import { toApiConditions } from '../extraction/fields'
import type { FieldState } from './fields'
import { DEFAULT_FIELDS } from './fields'
import { newGroup, newTerm, type ApiFilter, type Block, type GroupBlock } from './filter'
import { DEFAULT_FILTERS, MATCH_KINDS, type FilterState } from './filters'

/**
 * The search page's state in its URL, so a search survives a reload, can be shared, and Back
 * returns to the previous one. Only what is searched is kept: the submitted text and term filter,
 * the filters, the complete field conditions, the order and the page. Unreadable values are
 * ignored, so a hand-edited link never breaks the page.
 */
export const PARAMS = {
  query: 'q',
  terms: 'terms',
  repository: 'repo',
  uploader: 'uploader',
  name: 'name',
  from: 'from',
  to: 'to',
  match: 'match',
  similarity: 'sim',
  template: 'template',
  fields: 'fields',
  order: 'order',
  page: 'page',
} as const

const DAY = /^\d{4}-\d{2}-\d{2}$/

export function readQuery(params: URLSearchParams): string | null {
  const query = params.get(PARAMS.query)?.trim()
  return query ? query : null
}

export function readPage(params: URLSearchParams): number {
  const page = Number(params.get(PARAMS.page))
  return Number.isInteger(page) && page > 1 ? page : 1
}

// ---- Term filter ------------------------------------------------------------------------------

function isFilter(value: unknown): value is ApiFilter {
  if (typeof value !== 'object' || value === null) return false
  const filter = value as Record<string, unknown>
  switch (filter.type) {
    case 'term':
      return typeof filter.text === 'string' && filter.text.trim() !== ''
    case 'not':
      return isFilter(filter.operand)
    case 'and':
    case 'or':
      return Array.isArray(filter.operands) && filter.operands.length > 0 && filter.operands.every(isFilter)
    default:
      return false
  }
}

export function readTerms(params: URLSearchParams): ApiFilter | null {
  const raw = params.get(PARAMS.terms)
  if (raw === null) return null
  try {
    const value: unknown = JSON.parse(raw)
    return isFilter(value) ? value : null
  } catch {
    return null
  }
}

export function termsParam(filter: ApiFilter | null): string | null {
  return filter === null ? null : JSON.stringify(filter)
}

/** A builder block for a filter; a NOT becomes the block's exclude mark. */
function toBlock(filter: ApiFilter): Block {
  switch (filter.type) {
    case 'term':
      return newTerm(filter.text)
    case 'not': {
      const inner = toBlock(filter.operand)
      // A double NOT keeps its inner one inside a group of its own.
      return inner.exclude ? newGroup('and', [inner], true) : { ...inner, exclude: true }
    }
    default:
      return newGroup(filter.type, filter.operands.map(toBlock))
  }
}

/** The builder tree for a filter read from the URL; `toApiFilter` of it gives the filter back. */
export function builderFor(filter: ApiFilter): GroupBlock {
  const block = toBlock(filter)
  return block.kind === 'group' && !block.exclude ? block : newGroup('and', [block])
}

// ---- Filters ----------------------------------------------------------------------------------

export function readFilters(params: URLSearchParams): FilterState {
  const kinds = MATCH_KINDS.map((k) => k.value)
  const match = params.getAll(PARAMS.match).filter((m): m is MatchKind => kinds.includes(m as MatchKind))
  const similarity = Number(params.get(PARAMS.similarity))
  const day = (name: string) => {
    const value = params.get(name) ?? ''
    return DAY.test(value) ? value : ''
  }
  return {
    repositoryIds: params.getAll(PARAMS.repository),
    uploaderIds: params.getAll(PARAMS.uploader),
    name: params.get(PARAMS.name) ?? '',
    uploadedFrom: day(PARAMS.from),
    uploadedTo: day(PARAMS.to),
    match: match.length > 0 ? match : DEFAULT_FILTERS.match,
    minSimilarity: similarity > 0 && similarity < 1 ? similarity : 0,
  }
}

export function writeFilters(params: URLSearchParams, state: FilterState): void {
  setAll(params, PARAMS.repository, state.repositoryIds)
  setAll(params, PARAMS.uploader, state.uploaderIds)
  setOne(params, PARAMS.name, state.name === '' ? null : state.name)
  setOne(params, PARAMS.from, state.uploadedFrom === '' ? null : state.uploadedFrom)
  setOne(params, PARAMS.to, state.uploadedTo === '' ? null : state.uploadedTo)
  // All kinds of match are the default and are left out.
  setAll(params, PARAMS.match, state.match.length < MATCH_KINDS.length ? state.match : [])
  setOne(params, PARAMS.similarity, state.minSimilarity > 0 ? String(state.minSimilarity) : null)
}

// ---- Field conditions -------------------------------------------------------------------------

/** A condition in the URL: field key, operator and values. */
type UrlCondition = [string, FieldOperator, string[]]

// Drafts read from the URL count down, so their IDs never meet the field panel's, which count up.
let lastDraftId = 0

function isCondition(value: unknown): value is UrlCondition {
  return (
    Array.isArray(value) &&
    value.length === 3 &&
    typeof value[0] === 'string' &&
    typeof value[1] === 'string' &&
    Array.isArray(value[2]) &&
    value[2].every((v) => typeof v === 'string')
  )
}

export function readFields(params: URLSearchParams): FieldState {
  const templateId = params.get(PARAMS.template)
  if (!templateId) return DEFAULT_FIELDS
  let conditions: ConditionDraft[] = []
  try {
    const value: unknown = JSON.parse(params.get(PARAMS.fields) ?? '[]')
    if (Array.isArray(value)) {
      conditions = value.filter(isCondition).map(([key, operator, values]) => {
        lastDraftId -= 1
        return { id: lastDraftId, templateId, key, operator, values }
      })
    }
  } catch {
    // An unreadable list keeps no conditions.
  }
  const order = params.get(PARAMS.order)
  return {
    templateId,
    conditions,
    order: order ? { key: order.replace(/^-/, ''), descending: order.startsWith('-') } : null,
  }
}

/** The field part of the URL as one string, to tell whether the URL and the panel agree. */
export function fieldsKey(state: FieldState): string {
  const params = new URLSearchParams()
  writeFields(params, state)
  return params.toString()
}

/** Only complete conditions are kept: a draft being typed is not a search yet. */
export function writeFields(params: URLSearchParams, state: FieldState): void {
  const conditions: UrlCondition[] = toApiConditions(state.conditions).map((c) => [
    c.key,
    c.operator,
    (c.values ?? []).map(String),
  ])
  setOne(params, PARAMS.template, state.templateId)
  setOne(params, PARAMS.fields, state.templateId && conditions.length > 0 ? JSON.stringify(conditions) : null)
  setOne(
    params,
    PARAMS.order,
    state.templateId && state.order ? `${state.order.descending ? '-' : ''}${state.order.key}` : null,
  )
}

export function readFieldsKey(params: URLSearchParams): string {
  const only = new URLSearchParams()
  for (const name of [PARAMS.template, PARAMS.fields, PARAMS.order]) {
    const value = params.get(name)
    if (value !== null) only.set(name, value)
  }
  return only.toString()
}

// ---- Helpers ----------------------------------------------------------------------------------

export function setOne(params: URLSearchParams, name: string, value: string | null): void {
  if (value === null) params.delete(name)
  else params.set(name, value)
}

function setAll(params: URLSearchParams, name: string, values: readonly string[]): void {
  params.delete(name)
  for (const value of values) params.append(name, value)
}
