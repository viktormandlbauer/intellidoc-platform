import type { Schemas } from '../api/client'

/** The boolean filter of `POST /api/v1/search` (REQ-SRCH-6). */
export type ApiFilter =
  | Schemas['TermFilter']
  | Schemas['AndFilter']
  | Schemas['OrFilter']
  | Schemas['NotFilter']

// The API's limits (domain/search.py); checked here too, so the user sees them before searching.
export const FILTER_MAX_TERMS = 20
export const FILTER_MAX_DEPTH = 6
export const TERM_MAX_LENGTH = 200

export type Operator = 'and' | 'or'

/** A term in the builder; `exclude` puts a NOT in front of it. */
export interface TermBlock {
  kind: 'term'
  id: string
  text: string
  exclude: boolean
}

/** A group of blocks combined with AND or OR; `exclude` puts a NOT in front of it. */
export interface GroupBlock {
  kind: 'group'
  id: string
  operator: Operator
  exclude: boolean
  blocks: Block[]
}

export type Block = TermBlock | GroupBlock

let lastId = 0
function newId(): string {
  lastId += 1
  return `block-${lastId}`
}

export function newTerm(text = '', exclude = false): TermBlock {
  return { kind: 'term', id: newId(), text, exclude }
}

export function newGroup(operator: Operator = 'and', blocks: Block[] = [newTerm()], exclude = false): GroupBlock {
  return { kind: 'group', id: newId(), operator, exclude, blocks }
}

/**
 * The tree with the block `id` replaced by `change(block)`, or removed if it returns null.
 * The root itself is never removed.
 */
export function updateBlock(root: GroupBlock, id: string, change: (block: Block) => Block | null): GroupBlock {
  if (root.id === id) {
    const changed = change(root)
    return changed?.kind === 'group' ? changed : root
  }
  function visit(block: Block): Block | null {
    if (block.id === id) return change(block)
    if (block.kind === 'term') return block
    const blocks = block.blocks.map(visit).filter((b): b is Block => b !== null)
    return blocks.length === block.blocks.length && blocks.every((b, i) => b === block.blocks[i])
      ? block
      : { ...block, blocks }
  }
  return { ...root, blocks: root.blocks.map(visit).filter((b): b is Block => b !== null) }
}

/** Number of term blocks, empty ones included. */
export function countTermBlocks(block: Block): number {
  return block.kind === 'term' ? 1 : block.blocks.reduce((n, b) => n + countTermBlocks(b), 0)
}

/**
 * The builder tree as the API's filter, or null if it has no term with text.
 * Empty terms and empty groups are left out, and a group with one block is replaced by that
 * block, so the filter stays as shallow as the API's depth limit needs.
 */
export function toApiFilter(block: Block): ApiFilter | null {
  let filter: ApiFilter | null
  if (block.kind === 'term') {
    const text = block.text.trim()
    filter = text === '' ? null : { type: 'term', text }
  } else {
    const operands = block.blocks.map(toApiFilter).filter((f): f is ApiFilter => f !== null)
    filter = operands.length === 0 ? null : operands.length === 1 ? operands[0] : { type: block.operator, operands }
  }
  return filter !== null && block.exclude ? { type: 'not', operand: filter } : filter
}

export function filterDepth(filter: ApiFilter): number {
  switch (filter.type) {
    case 'term':
      return 1
    case 'not':
      return 1 + filterDepth(filter.operand)
    default:
      return 1 + Math.max(...filter.operands.map(filterDepth))
  }
}

export function filterTerms(filter: ApiFilter): number {
  switch (filter.type) {
    case 'term':
      return 1
    case 'not':
      return filterTerms(filter.operand)
    default:
      return filter.operands.reduce((n, f) => n + filterTerms(f), 0)
  }
}

/** Terms under an even number of NOTs: the ones the API looks documents up by. */
export function positiveTerms(filter: ApiFilter, negated = false): string[] {
  switch (filter.type) {
    case 'term':
      return negated ? [] : [filter.text]
    case 'not':
      return positiveTerms(filter.operand, !negated)
    default:
      return filter.operands.flatMap((f) => positiveTerms(f, negated))
  }
}

/** A readable form of the filter, e.g. `("Rechnung" OR "invoice") AND NOT "Entwurf"`. */
export function describeFilter(filter: ApiFilter): string {
  switch (filter.type) {
    case 'term':
      return `"${filter.text}"`
    case 'not':
      return `NOT ${nested(filter.operand)}`
    default:
      return filter.operands.map(nested).join(filter.type === 'and' ? ' AND ' : ' OR ')
  }
}

function nested(filter: ApiFilter): string {
  const text = describeFilter(filter)
  return filter.type === 'and' || filter.type === 'or' ? `(${text})` : text
}

/** Why the API would reject this search, or null if it is valid. */
export function searchProblem(
  query: string | null,
  filter: ApiFilter | null,
  hasFieldConditions = false,
): string | null {
  if (query === null && filter === null) {
    return hasFieldConditions ? null : 'Enter a search text, a filter term or a field condition.'
  }
  if (filter === null) return null
  if (filterTerms(filter) > FILTER_MAX_TERMS) return `A filter has at most ${FILTER_MAX_TERMS} terms.`
  if (filterDepth(filter) > FILTER_MAX_DEPTH) {
    return `A filter is nested at most ${FILTER_MAX_DEPTH} levels deep (each NOT counts as a level).`
  }
  if (query === null && !hasFieldConditions && positiveTerms(filter).length === 0) {
    return 'Without a search text, the filter needs at least one term that is not excluded.'
  }
  return null
}
