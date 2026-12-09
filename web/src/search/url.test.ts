import { DEFAULT_FIELDS, type FieldState } from './fields'
import { toApiFilter, type ApiFilter } from './filter'
import { DEFAULT_FILTERS, type FilterState } from './filters'
import {
  builderFor,
  fieldsKey,
  readFields,
  readFieldsKey,
  readFilters,
  readPage,
  readQuery,
  readTerms,
  termsParam,
  writeFields,
  writeFilters,
} from './url'

test('the default filters leave no trace in the URL and read back as the default', () => {
  const params = new URLSearchParams('context=c1')
  writeFilters(params, DEFAULT_FILTERS)
  expect(params.toString()).toBe('context=c1')
  expect(readFilters(params)).toEqual(DEFAULT_FILTERS)
})

test('filters survive the URL', () => {
  const filters: FilterState = {
    repositoryIds: ['r1', 'r2'],
    uploaderIds: ['u1'],
    name: 'Rahmen vertrag',
    uploadedFrom: '2026-01-01',
    uploadedTo: '2026-03-31',
    match: ['keyword', 'exact'],
    minSimilarity: 0.6,
  }
  const params = new URLSearchParams()
  writeFilters(params, filters)
  expect(readFilters(new URLSearchParams(params.toString()))).toEqual(filters)
})

test('unreadable filter values are ignored', () => {
  expect(readFilters(new URLSearchParams('from=yesterday&match=fuzzy&sim=7'))).toEqual(DEFAULT_FILTERS)
})

test('query and page are read leniently', () => {
  expect(readQuery(new URLSearchParams('q=%20Frist%20'))).toBe('Frist')
  expect(readQuery(new URLSearchParams('q=%20'))).toBeNull()
  expect(readPage(new URLSearchParams('page=3'))).toBe(3)
  expect(readPage(new URLSearchParams('page=-1'))).toBe(1)
  expect(readPage(new URLSearchParams('page=two'))).toBe(1)
})

test('a term filter survives the URL and gives the same filter back from the builder', () => {
  const filter: ApiFilter = {
    type: 'and',
    operands: [
      { type: 'or', operands: [{ type: 'term', text: 'Rechnung' }, { type: 'term', text: 'invoice' }] },
      { type: 'not', operand: { type: 'term', text: 'Entwurf' } },
      { type: 'not', operand: { type: 'not', operand: { type: 'term', text: '2024-117' } } },
    ],
  }
  const params = new URLSearchParams({ terms: termsParam(filter)! })
  const read = readTerms(params)!
  expect(read).toEqual(filter)
  expect(toApiFilter(builderFor(read))).toEqual(filter)
  // A single term or a NOT at the top still becomes a group the builder can edit.
  expect(toApiFilter(builderFor({ type: 'term', text: 'Frist' }))).toEqual({ type: 'term', text: 'Frist' })
  const negated: ApiFilter = { type: 'not', operand: { type: 'or', operands: filter.operands.slice(0, 2) } }
  expect(toApiFilter(builderFor(negated))).toEqual(negated)
})

test('a malformed term filter is ignored', () => {
  expect(readTerms(new URLSearchParams('terms={'))).toBeNull()
  expect(readTerms(new URLSearchParams({ terms: '{"type":"and","operands":[]}' }))).toBeNull()
  expect(readTerms(new URLSearchParams({ terms: '{"type":"term","text":" "}' }))).toBeNull()
})

test('complete field conditions and the order survive the URL; drafts being typed do not', () => {
  const fields: FieldState = {
    templateId: 't1',
    conditions: [
      { id: 1, templateId: 't1', key: 'total', operator: 'at_least', values: ['1000'] },
      { id: 2, templateId: 't1', key: 'vendor', operator: 'any_of', values: ['ACME', 'Contoso'] },
      { id: 3, templateId: 't1', key: 'issue_date', operator: 'below', values: [''] },
    ],
    order: { key: 'total', descending: true },
  }
  const params = new URLSearchParams('q=Rechnung')
  writeFields(params, fields)
  expect(readFieldsKey(params)).toBe(fieldsKey(fields))

  const read = readFields(params)
  expect(read.templateId).toBe('t1')
  expect(read.order).toEqual({ key: 'total', descending: true })
  expect(read.conditions.map(({ key, operator, values }) => [key, operator, values])).toEqual([
    ['total', 'at_least', ['1000']],
    ['vendor', 'any_of', ['ACME', 'Contoso']],
  ])
  // IDs of drafts read from the URL never meet the field panel's, which count up from 1.
  expect(read.conditions.every((c) => c.id < 0)).toBe(true)

  writeFields(params, DEFAULT_FIELDS)
  expect(params.toString()).toBe('q=Rechnung')
  expect(readFields(params)).toEqual(DEFAULT_FIELDS)
})
