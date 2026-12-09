import type { AnswerSource } from '../api/client'
import { answerParts, groupSources } from './citations'

function source(number: number, document: string, page: number, cited = false): AnswerSource {
  return {
    number,
    document_id: document,
    document_name: `${document}.pdf`,
    repository_id: 'r1',
    repository_name: 'Legal',
    page,
    cited,
  }
}

test('citation markers are split from the text in every form the API recognises', () => {
  expect(answerParts('Drei Monate [1]. Zum Quartalsende [2, 3] oder [ 1 ; 3 ].', new Set([1, 2, 3]))).toEqual([
    { kind: 'text', text: 'Drei Monate ' },
    { kind: 'citation', numbers: [1] },
    { kind: 'text', text: '. Zum Quartalsende ' },
    { kind: 'citation', numbers: [2, 3] },
    { kind: 'text', text: ' oder ' },
    { kind: 'citation', numbers: [1, 3] },
    { kind: 'text', text: '.' },
  ])
})

test('a bracketed number that names no source stays text', () => {
  expect(answerParts('Paragraph [7] and [1, 7] apply [1]', new Set([1]))).toEqual([
    { kind: 'text', text: 'Paragraph [7] and [1, 7] apply ' },
    { kind: 'citation', numbers: [1] },
  ])
})

test('text without markers is one part, and empty text none', () => {
  expect(answerParts('No citation.', new Set([1]))).toEqual([{ kind: 'text', text: 'No citation.' }])
  expect(answerParts('', new Set([1]))).toEqual([])
})

test('sources of the same page are listed once, in the order of their first number', () => {
  const groups = groupSources([
    source(3, 'b', 1),
    source(1, 'a', 1),
    source(2, 'a', 1, true),
    source(4, 'a', 2),
    source(5, 'a', 1),
  ])

  expect(groups.map((g) => [g.document_id, g.page, g.numbers, g.cited])).toEqual([
    ['a', 1, [1, 2, 5], true],
    ['b', 1, [3], false],
    ['a', 2, [4], false],
  ])
})
