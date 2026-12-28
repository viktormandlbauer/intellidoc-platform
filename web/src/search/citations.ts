import type { AnswerSource } from '../api/client'

/** The answer's citation markers, as the API recognises them: `[1]`, `[1, 3]` or `[2; 4]`. */
const MARKER = /\[\s*(\d{1,3}(?:\s*[,;]\s*\d{1,3})*)\s*\]/g

export type AnswerPart = { kind: 'text'; text: string } | { kind: 'citation'; numbers: number[] }

/**
 * Splits an answer into text and citation markers. A marker is kept as text unless every number in
 * it names a source, so a bracketed number that is not a citation stays as written.
 */
export function answerParts(text: string, sourceNumbers: ReadonlySet<number>): AnswerPart[] {
  const parts: AnswerPart[] = []
  let last = 0
  for (const match of text.matchAll(MARKER)) {
    const numbers = match[1].split(/[,;]/).map((n) => Number(n.trim()))
    if (!numbers.every((n) => sourceNumbers.has(n))) continue
    if (match.index > last) parts.push({ kind: 'text', text: text.slice(last, match.index) })
    parts.push({ kind: 'citation', numbers })
    last = match.index + match[0].length
  }
  if (last < text.length) parts.push({ kind: 'text', text: text.slice(last) })
  return parts
}

/** Sources that point to the same page of the same document, listed once. */
export interface SourceGroup {
  document_id: string
  document_name: string
  repository_name: string
  page: number
  /** The numbers the answer can cite the page by, ascending. */
  numbers: number[]
  /** Whether the answer cites any of them. */
  cited: boolean
}

/**
 * Several passages of one page are separate sources to the model, but one place to look for the
 * reader: they are grouped by document and page, in the order of their first number.
 */
export function groupSources(sources: readonly AnswerSource[]): SourceGroup[] {
  const groups = new Map<string, SourceGroup>()
  for (const source of [...sources].sort((a, b) => a.number - b.number)) {
    const key = `${source.document_id}:${source.page}`
    const group = groups.get(key)
    if (group) {
      group.numbers.push(source.number)
      group.cited ||= source.cited
    } else {
      groups.set(key, {
        document_id: source.document_id,
        document_name: source.document_name,
        repository_name: source.repository_name,
        page: source.page,
        numbers: [source.number],
        cited: source.cited,
      })
    }
  }
  return [...groups.values()]
}
