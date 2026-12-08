import type { AnswerResponse } from '../api/client'

/** Earlier turns a follow-up question may refer to; the API accepts at most this many (REQ-ANS-6). */
export const HISTORY_TURNS = 3
/** Longest earlier answer the API accepts. */
export const HISTORY_ANSWER_MAX = 4000

/** One question of a conversation and what happened to it. */
export interface Exchange {
  id: number
  question: string
  /** The final answer; undefined while it is being written or if it failed. */
  answer?: AnswerResponse
  error?: string
}

export interface Turn {
  question: string
  answer: string
}

/**
 * The history sent with a follow-up question: the last finished exchanges, oldest first. An
 * exchange without an answer is sent with an empty answer, so the question still gives context.
 */
export function historyOf(exchanges: readonly Exchange[]): Turn[] {
  return exchanges
    .filter((exchange) => exchange.answer !== undefined)
    .slice(-HISTORY_TURNS)
    .map((exchange) => ({
      question: exchange.question,
      answer: (exchange.answer?.answer ?? '').slice(0, HISTORY_ANSWER_MAX),
    }))
}
