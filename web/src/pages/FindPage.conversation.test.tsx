import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { FindPage } from './FindPage'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function sse(...events: [string, unknown][]): Response {
  const text = events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('')
  return new Response(text, { status: 200, headers: { 'Content-Type': 'text/event-stream' } })
}

const SOURCE = {
  number: 1,
  document_id: 'd1',
  document_name: 'Rahmenvertrag.pdf',
  repository_id: 'r1',
  repository_name: 'Legal',
  page: 2,
  cited: false,
}

const HIT = {
  document_id: 'd1',
  document_name: 'Rahmenvertrag.pdf',
  repository_id: 'r1',
  repository_name: 'Legal',
  page: 2,
  excerpt: 'Die Kündigungsfrist beträgt drei Monate.',
  score: 0.03,
  uploader: { id: 'u1', username: 'carol' },
  uploaded_at: '2026-12-01T09:30:00Z',
  template_name: null,
  fields: [],
  passage_id: 'p1',
}

const CONTEXT = {
  id: 'c1',
  name: 'Verträge',
  created_at: '2026-12-01T09:30:00Z',
  updated_at: '2026-12-01T09:30:00Z',
  documents: [] as unknown[],
  passages: [] as unknown[],
  unavailable_count: 0,
}

const PASSAGE = {
  id: 'p1',
  document_id: 'd1',
  document_name: 'Rahmenvertrag.pdf',
  repository_id: 'r1',
  repository_name: 'Legal',
  page: 2,
  text: 'Die Kündigungsfrist beträgt drei Monate.',
  added_at: '2026-12-01T09:31:00Z',
}

function answer(text: string, searchQuestion: string | null) {
  return {
    answered: true,
    answer: text,
    message: null,
    sources: [{ ...SOURCE, cited: true, quote: 'Die Kündigungsfrist beträgt drei Monate.', supported: true }],
    semantic: true,
    search_question: searchQuestion,
  }
}

/** Matches a paragraph by its whole text, also when citations inside it are links. */
function paragraph(text: string) {
  return (_: string, element: Element | null) => element?.tagName === 'P' && element.textContent === text
}

interface Call {
  method: string
  path: string
  body: unknown
}

function renderPage(route = '/', initial: typeof CONTEXT = CONTEXT) {
  const calls: Call[] = []
  let context = initial
  let asked = 0
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request
      const path = new URL(request.url).pathname
      const body = request.method === 'POST' ? await request.json() : undefined
      calls.push({ method: request.method, path, body })
      if (path === '/api/v1/search') {
        return json({
          items: [HIT],
          total: 1,
          offset: 0,
          limit: 10,
          semantic: true,
          facets: { repositories: [], uploaders: [], fields: [] },
        })
      }
      if (path === '/api/v1/contexts/c1/passages/p1' && request.method === 'PUT') {
        context = { ...CONTEXT, passages: [PASSAGE] }
        return json(context)
      }
      if (path === '/api/v1/contexts/c1') return json(context)
      if (path === '/api/v1/contexts/c1/answers/stream') {
        asked += 1
        const searched = asked === 1 ? null : 'Wie lang ist die Kündigungsfrist im Rahmenvertrag?'
        const final = asked === 1 ? 'Drei Monate [1].' : 'Zum Quartalsende [1].'
        const [first, second] = final.split(' ')
        return sse(
          ['start', { sources: [SOURCE], semantic: true, search_question: searched }],
          ['delta', { text: first }],
          ['delta', { text: ' ' + second }],
          ['done', answer(final, searched)],
        )
      }
      if (path === '/api/v1/answers/stream') {
        return sse(
          ['start', { sources: [SOURCE], semantic: true, search_question: null }],
          ['done', answer('Drei Monate [1].', null)],
        )
      }
      if (path === '/api/v1/contexts') {
        return json({ items: [{ ...CONTEXT, document_count: 0, passage_count: 0 }], total: 1, offset: 0, limit: 200 })
      }
      return json({ items: [], total: 0, offset: 0, limit: 200 })
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <MantineProvider env="test">
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={[route]}>
          <FindPage />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
  return calls
}

beforeAll(() => {
  window.matchMedia ??= ((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as typeof window.matchMedia
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
})

afterEach(() => {
  vi.unstubAllGlobals()
})

test('the passage of a hit can be added to the context on its own', async () => {
  const user = userEvent.setup()
  const calls = renderPage('/?context=c1')

  await user.type(screen.getByLabelText('Search'), 'Kündigungsfrist')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  await user.click(await screen.findByRole('button', { name: 'Add passage' }))

  expect(await screen.findByRole('button', { name: 'Passage in context' })).toBeInTheDocument()
  expect(calls.some((c) => c.method === 'PUT' && c.path === '/api/v1/contexts/c1/passages/p1')).toBe(true)
  expect(await screen.findByText('Rahmenvertrag.pdf, page 2')).toBeInTheDocument()
  expect(screen.getByText('0 documents · 1 passage')).toBeInTheDocument()
})

test('answers stream in and a follow-up sends the conversation', async () => {
  const user = userEvent.setup()
  const calls = renderPage('/?context=c1', { ...CONTEXT, passages: [PASSAGE] })
  await screen.findByText(/Asking about/)
  await screen.findByText('context "Verträge"')

  const box = screen.getByPlaceholderText('Ask in German or English')
  await user.type(box, 'Wie lang ist die Kündigungsfrist?')
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  expect(await screen.findByText(paragraph('Drei Monate [1].'))).toBeInTheDocument()
  expect(screen.getByText('[1] “Die Kündigungsfrist beträgt drei Monate.”')).toBeInTheDocument()
  // The citation links to the page of its source.
  expect(screen.getByRole('link', { name: 'Source 1: Rahmenvertrag.pdf, page 2' })).toHaveAttribute(
    'href',
    '/documents/d1?page=2',
  )

  await user.type(screen.getByPlaceholderText(/follow-up question/), 'Und zu welchem Termin?{Enter}')
  expect(await screen.findByText(paragraph('Zum Quartalsende [1].'))).toBeInTheDocument()
  expect(screen.getByText('Searched as: Wie lang ist die Kündigungsfrist im Rahmenvertrag?')).toBeInTheDocument()

  const asks = calls.filter((c) => c.path === '/api/v1/contexts/c1/answers/stream')
  expect(asks.map((c) => c.body)).toEqual([
    { question: 'Wie lang ist die Kündigungsfrist?', history: [] },
    {
      question: 'Und zu welchem Termin?',
      history: [{ question: 'Wie lang ist die Kündigungsfrist?', answer: 'Drei Monate [1].' }],
    },
  ])

  // A new conversation forgets the earlier questions.
  await user.click(screen.getByRole('button', { name: 'New conversation' }))
  expect(screen.queryByText(paragraph('Drei Monate [1].'))).not.toBeInTheDocument()
})

test('without a context, a question is about the documents found unless the user widens it', async () => {
  const user = userEvent.setup()
  const calls = renderPage('/')
  expect(await screen.findByText(/Search first to ask about only the documents found/)).toBeInTheDocument()

  await user.type(screen.getByLabelText('Search'), 'Kündigungsfrist')
  await user.click(screen.getByRole('button', { name: 'Search' }))
  expect(await screen.findByText('the document found')).toBeInTheDocument()

  const box = screen.getByPlaceholderText('Ask in German or English')
  await user.type(box, 'Wie lang ist die Kündigungsfrist?{Enter}')
  expect(await screen.findByText(paragraph('Drei Monate [1].'))).toBeInTheDocument()

  // The documents found are looked up once more, best-ranked first, and sent as a document filter.
  const lookup = calls.filter((c) => c.path === '/api/v1/search').at(-1)!.body as Record<string, unknown>
  expect(lookup).toMatchObject({ query: 'Kündigungsfrist', offset: 0, limit: 100 })
  let asks = calls.filter((c) => c.path === '/api/v1/answers/stream')
  expect(asks.at(-1)!.body).toMatchObject({ filters: { document_ids: ['d1'] } })

  await user.click(screen.getByText('All documents'))
  expect(screen.getByText('all documents you can search')).toBeInTheDocument()
  await user.type(screen.getByPlaceholderText(/follow-up question/), 'Und wo steht das?{Enter}')
  await screen.findAllByText(paragraph('Drei Monate [1].')).then((found) => expect(found).toHaveLength(2))
  asks = calls.filter((c) => c.path === '/api/v1/answers/stream')
  expect((asks.at(-1)!.body as { filters: object }).filters).not.toHaveProperty('document_ids')
})
