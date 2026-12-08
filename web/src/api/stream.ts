import { ApiError, type AnswerResponse, type AnswerSource } from './client'

/** The `start` event: generation has begun with these passages, none cited yet (ADR-0020). */
export interface AnswerStart {
  sources: AnswerSource[]
  semantic: boolean
  search_question: string | null
}

export interface AnswerStreamHandlers {
  onStart?: (start: AnswerStart) => void
  /** The next piece of the answer as the model writes it. */
  onDelta?: (text: string) => void
}

interface StreamEvent {
  name: string
  data: unknown
}

/** One server-sent event block (lines up to a blank line); null if it carries no data. */
export function parseEvent(block: string): StreamEvent | null {
  let name = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) name = line.slice('event:'.length).trim()
    else if (line.startsWith('data:')) data.push(line.slice('data:'.length).trimStart())
  }
  if (data.length === 0) return null
  return { name, data: JSON.parse(data.join('\n')) }
}

/**
 * Reads an answer stream of `/answers/stream` or `/contexts/{id}/answers/stream` and resolves with
 * the final answer of its `done` event. An `error` event, or a stream that ends without `done`,
 * rejects with an ApiError.
 */
export async function readAnswerStream(
  body: ReadableStream<Uint8Array>,
  handlers: AnswerStreamHandlers = {},
): Promise<AnswerResponse> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    for (;;) {
      const { value, done } = await reader.read()
      buffer += value === undefined ? decoder.decode() : decoder.decode(value, { stream: !done })
      // Events end with a blank line; CRLF line endings are accepted as well.
      buffer = buffer.replace(/\r\n/g, '\n')
      let end = buffer.indexOf('\n\n')
      while (end >= 0) {
        const event = parseEvent(buffer.slice(0, end))
        buffer = buffer.slice(end + 2)
        end = buffer.indexOf('\n\n')
        if (event === null) continue
        switch (event.name) {
          case 'start':
            handlers.onStart?.(event.data as AnswerStart)
            break
          case 'delta':
            handlers.onDelta?.((event.data as { text: string }).text)
            break
          case 'done':
            return event.data as AnswerResponse
          case 'error': {
            const error = event.data as { code: string; message: string }
            throw new ApiError(503, error.code, error.message)
          }
        }
      }
      if (done) {
        throw new ApiError(0, 'stream_ended', 'The answer stream ended before the answer was complete.')
      }
    }
  } finally {
    // Stops the request when the answer is complete or reading failed.
    reader.cancel().catch(() => undefined)
  }
}
