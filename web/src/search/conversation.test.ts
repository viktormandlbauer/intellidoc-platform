import type { AnswerResponse } from '../api/client'
import { HISTORY_ANSWER_MAX, HISTORY_TURNS, historyOf, type Exchange } from './conversation'

function answered(text: string | null): AnswerResponse {
  return { answered: text !== null, answer: text, message: null, sources: [], semantic: true, search_question: null }
}

test('the history holds the last finished exchanges, oldest first', () => {
  const exchanges: Exchange[] = [1, 2, 3, 4].map((n) => ({ id: n, question: `Q${n}?`, answer: answered(`A${n}.`) }))

  expect(historyOf(exchanges)).toEqual([
    { question: 'Q2?', answer: 'A2.' },
    { question: 'Q3?', answer: 'A3.' },
    { question: 'Q4?', answer: 'A4.' },
  ])
  expect(historyOf(exchanges)).toHaveLength(HISTORY_TURNS)
})

test('failed exchanges are left out; unanswered ones are sent with an empty answer', () => {
  const exchanges: Exchange[] = [
    { id: 1, question: 'Q1?', answer: answered(null) },
    { id: 2, question: 'Q2?', error: 'The answer model is not available.' },
  ]

  expect(historyOf(exchanges)).toEqual([{ question: 'Q1?', answer: '' }])
})

test('long answers are cut to what the API accepts', () => {
  const [turn] = historyOf([{ id: 1, question: 'Q?', answer: answered('x'.repeat(HISTORY_ANSWER_MAX + 10)) }])

  expect(turn.answer).toHaveLength(HISTORY_ANSWER_MAX)
})
