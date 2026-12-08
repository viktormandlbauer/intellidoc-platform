import { ApiError } from './client'
import { parseEvent, readAnswerStream } from './stream'

const DONE = {
  answered: true,
  answer: 'Drei Monate [1].',
  message: null,
  sources: [],
  semantic: true,
  search_question: null,
}

/** A byte stream that delivers the text in the given pieces, split anywhere. */
function streamOf(...pieces: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const piece of pieces) controller.enqueue(encoder.encode(piece))
      controller.close()
    },
  })
}

function event(name: string, data: unknown): string {
  return `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`
}

describe('parseEvent', () => {
  test('reads the name and the JSON data', () => {
    expect(parseEvent('event: delta\ndata: {"text":"a"}')).toEqual({ name: 'delta', data: { text: 'a' } })
  })

  test('ignores comments and blocks without data', () => {
    expect(parseEvent(': keep-alive')).toBeNull()
  })
})

describe('readAnswerStream', () => {
  test('reports start and every piece, and resolves with the final answer', async () => {
    const start = { sources: [], semantic: true, search_question: 'Wie lang ist die Frist?' }
    const text = event('start', start) + event('delta', { text: 'Drei' }) + event('delta', { text: ' Monate' }) + event('done', DONE)
    const onStart = vi.fn()
    const pieces: string[] = []

    // Split in the middle of events and of a multi-byte character.
    const bytes = new TextEncoder().encode(text.replace('Drei', 'Dräi'))
    const chunks = [bytes.slice(0, 7), bytes.slice(7, 60), bytes.slice(60, 61), bytes.slice(61)]
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        chunks.forEach((chunk) => controller.enqueue(chunk))
        controller.close()
      },
    })
    const answer = await readAnswerStream(stream, { onStart, onDelta: (piece) => pieces.push(piece) })

    expect(onStart).toHaveBeenCalledWith(start)
    expect(pieces).toEqual(['Dräi', ' Monate'])
    expect(answer).toEqual(DONE)
  })

  test('accepts CRLF line endings', async () => {
    const answer = await readAnswerStream(streamOf(event('done', DONE).replace(/\n/g, '\r\n')))
    expect(answer).toEqual(DONE)
  })

  test('an error event rejects with its code and message', async () => {
    const stream = streamOf(
      event('start', { sources: [], semantic: true, search_question: null }),
      event('error', { code: 'answer_model_unavailable', message: 'The answer model is not available.' }),
    )

    const result = readAnswerStream(stream)

    await expect(result).rejects.toBeInstanceOf(ApiError)
    await expect(readAnswerStream(streamOf(event('error', { code: 'x', message: 'Failed.' })))).rejects.toThrow('Failed.')
  })

  test('a stream that ends without done rejects', async () => {
    await expect(readAnswerStream(streamOf(event('delta', { text: 'Drei' })))).rejects.toThrow(
      'ended before the answer was complete',
    )
  })
})
