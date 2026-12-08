import {
  FILTER_MAX_DEPTH,
  FILTER_MAX_TERMS,
  countTermBlocks,
  describeFilter,
  newGroup,
  newTerm,
  positiveTerms,
  searchProblem,
  toApiFilter,
  updateBlock,
  type ApiFilter,
  type Block,
} from './filter'

const term = (text: string): ApiFilter => ({ type: 'term', text })

test('converts nested groups, exclusions and operators', () => {
  const root = newGroup('and', [
    newGroup('or', [newTerm('Rechnung'), newTerm(' invoice ')]),
    newTerm('2024-117'),
    newTerm('Entwurf', true),
  ])

  const filter = toApiFilter(root)

  expect(filter).toEqual({
    type: 'and',
    operands: [
      { type: 'or', operands: [term('Rechnung'), term('invoice')] },
      term('2024-117'),
      { type: 'not', operand: term('Entwurf') },
    ],
  })
  expect(describeFilter(filter!)).toBe('("Rechnung" OR "invoice") AND "2024-117" AND NOT "Entwurf"')
  expect(positiveTerms(filter!)).toEqual(['Rechnung', 'invoice', '2024-117'])
})

test('leaves out empty terms and groups and flattens groups of one block', () => {
  const root = newGroup('and', [
    newTerm('  '),
    newGroup('or', [newTerm('')]),
    newGroup('or', [newGroup('and', [newTerm('Vertrag')])], true),
  ])

  expect(toApiFilter(root)).toEqual({ type: 'not', operand: term('Vertrag') })
  expect(toApiFilter(newGroup('and', []))).toBeNull()
})

test('updates and removes blocks by id without touching the others', () => {
  const kept = newTerm('a')
  const changed = newTerm('b')
  const inner = newGroup('or', [changed])
  const root = newGroup('and', [kept, inner])

  const renamed = updateBlock(root, changed.id, (b) => ({ ...b, text: 'c' }) as Block)
  expect(toApiFilter(renamed)).toEqual({ type: 'and', operands: [term('a'), term('c')] })
  expect(renamed.blocks[0]).toBe(kept)
  expect(toApiFilter(root)).toEqual({ type: 'and', operands: [term('a'), term('b')] })

  const removed = updateBlock(root, inner.id, () => null)
  expect(removed.blocks).toEqual([kept])
  expect(updateBlock(root, root.id, () => null)).toBe(root)
  expect(countTermBlocks(root)).toBe(2)
})

test('reports the problems the API would reject', () => {
  expect(searchProblem(null, null)).toMatch(/search text, a filter term or a field condition/)
  expect(searchProblem('2024-117', null)).toBeNull()
  expect(searchProblem(null, { type: 'not', operand: term('Entwurf') })).toMatch(/not excluded/)
  expect(searchProblem('Vertrag', { type: 'not', operand: term('Entwurf') })).toBeNull()
  // Field conditions alone are a search (REQ-SRCH-10).
  expect(searchProblem(null, null, true)).toBeNull()
  expect(searchProblem(null, { type: 'not', operand: term('Entwurf') }, true)).toBeNull()

  const many: ApiFilter = { type: 'or', operands: Array.from({ length: FILTER_MAX_TERMS + 1 }, (_, n) => term(`${n}`)) }
  expect(searchProblem('x', many)).toMatch(/at most 20 terms/)

  let deep: ApiFilter = term('x')
  for (let level = 1; level < FILTER_MAX_DEPTH; level++) deep = { type: 'not', operand: deep }
  expect(searchProblem('x', deep)).toBeNull()
  expect(searchProblem('x', { type: 'not', operand: deep })).toMatch(/levels deep/)
})
