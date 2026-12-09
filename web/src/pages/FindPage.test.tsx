import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useLocation, useNavigate } from 'react-router'
import { FindPage } from './FindPage'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const HIT = {
  document_id: 'd1',
  document_name: 'Rahmenvertrag.pdf',
  repository_id: 'r1',
  repository_name: 'Legal',
  page: 3,
  excerpt: 'Rechnung zum Rahmenvertrag 2024-117',
  score: 0.03,
  uploader: { id: 'u1', username: 'carol' },
  uploaded_at: '2026-12-01T09:30:00Z',
  template_name: null,
  fields: [],
}

/** Shows the URL's query and offers Back, as the browser would. */
function Location() {
  const location = useLocation()
  const navigate = useNavigate()
  return (
    <>
      <output data-testid="location">{location.search}</output>
      <button type="button" onClick={() => navigate(-1)}>
        Browser back
      </button>
    </>
  )
}

function renderPage(route = '/') {
  const searches: unknown[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request
      if (request.url.endsWith('/api/v1/search')) {
        searches.push(await request.json())
        return json({
          items: [HIT],
          total: 1,
          offset: 0,
          limit: 10,
          semantic: false,
          facets: { repositories: [], uploaders: [], fields: [] },
        })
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
          <Location />
        </MemoryRouter>
      </QueryClientProvider>
    </MantineProvider>,
  )
  return searches
}

beforeAll(() => {
  // Mantine reads these browser APIs, which jsdom does not provide.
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

test('builds a nested filter and searches with it alone', async () => {
  const user = userEvent.setup()
  const searches = renderPage()

  await user.click(screen.getByRole('button', { name: 'Term filter' }))
  const filter = screen.getByRole('group', { name: 'Filter' })
  await user.type(within(filter).getByLabelText('Filter term'), 'Rechnung')
  await user.click(within(filter).getAllByRole('button', { name: 'Term' }).at(-1)!)
  await user.type(within(filter).getAllByLabelText('Filter term')[1], 'Entwurf')
  await user.click(within(filter).getAllByRole('checkbox', { name: 'NOT' })[1])
  // A nested group: its blocks are combined with OR, the opposite of the outer AND.
  await user.click(within(filter).getAllByRole('button', { name: 'Group' }).at(-1)!)
  const nested = screen.getByRole('group', { name: 'OR group' })
  await user.type(within(nested).getByLabelText('Filter term'), '2024-117')
  await user.click(within(nested).getByRole('button', { name: 'Term' }))
  await user.type(within(nested).getAllByLabelText('Filter term')[1], '2024-118')

  expect(screen.getByTestId('filter-preview')).toHaveTextContent(
    'Only documents matching: "Rechnung" AND NOT "Entwurf" AND ("2024-117" OR "2024-118")',
  )

  await user.click(screen.getByRole('button', { name: 'Search' }))

  expect(await screen.findByText('Rahmenvertrag.pdf')).toBeInTheDocument()
  expect(searches).toEqual([
    {
      filter: {
        type: 'and',
        operands: [
          { type: 'term', text: 'Rechnung' },
          { type: 'not', operand: { type: 'term', text: 'Entwurf' } },
          {
            type: 'or',
            operands: [
              { type: 'term', text: '2024-117' },
              { type: 'term', text: '2024-118' },
            ],
          },
        ],
      },
      // The metadata filters are always sent; by default they only list every kind of match.
      filters: { match: ['keyword', 'exact', 'semantic'] },
      offset: 0,
      limit: 10,
    },
  ])
  // Searching by filter alone never runs the semantic part; that is not shown as a fallback.
  expect(screen.queryByText(/Keyword matching only/)).not.toBeInTheDocument()
})

test('an excluded term alone is not searched and the reason is shown', async () => {
  const user = userEvent.setup()
  const searches = renderPage()

  await user.click(screen.getByRole('button', { name: 'Term filter' }))
  await user.type(screen.getByLabelText('Filter term'), 'Entwurf')
  await user.click(screen.getByRole('checkbox', { name: 'NOT' }))
  await user.click(screen.getByRole('button', { name: 'Search' }))

  expect(await screen.findByText(/needs at least one term that is not excluded/)).toBeInTheDocument()
  expect(searches).toEqual([])
})

test('removing a block updates the filter', async () => {
  const user = userEvent.setup()
  renderPage()

  await user.click(screen.getByRole('button', { name: 'Term filter' }))
  await user.type(screen.getByLabelText('Filter term'), 'Vertrag')
  await user.click(screen.getByRole('button', { name: 'Term' }))
  await user.type(screen.getAllByLabelText('Filter term')[1], 'contract')
  await user.click(screen.getByText('Any of (OR)'))
  expect(screen.getByTestId('filter-preview')).toHaveTextContent('"Vertrag" OR "contract"')

  await user.click(screen.getAllByRole('button', { name: 'Remove term' })[0])
  expect(screen.getByTestId('filter-preview')).toHaveTextContent('Only documents matching: "contract"')
})

function urlParams(): URLSearchParams {
  return new URLSearchParams(screen.getByTestId('location').textContent ?? '')
}

test('a search is kept in the URL, and Back returns to the one before', async () => {
  const user = userEvent.setup()
  const searches = renderPage('/')
  const box = screen.getByLabelText('Search')

  await user.type(box, 'Rahmenvertrag{Enter}')
  await screen.findByText('Rahmenvertrag.pdf')
  expect(urlParams().get('q')).toBe('Rahmenvertrag')

  await user.clear(box)
  await user.type(box, 'Kündigungsfrist{Enter}')
  expect(urlParams().get('q')).toBe('Kündigungsfrist')
  expect(searches.at(-1)).toMatchObject({ query: 'Kündigungsfrist' })

  await user.click(screen.getByRole('button', { name: 'Browser back' }))
  expect(urlParams().get('q')).toBe('Rahmenvertrag')
  expect(box).toHaveValue('Rahmenvertrag')
})

test('a shared link searches at once with its text, terms and filters', async () => {
  const terms = JSON.stringify({ type: 'not', operand: { type: 'term', text: 'Entwurf' } })
  const route = `/?${new URLSearchParams({ q: 'Rechnung', terms, repo: 'r1', name: 'Rahmen', page: '2' })}`
  const searches = renderPage(route)

  await screen.findByText('Rahmenvertrag.pdf')
  expect(searches[0]).toMatchObject({
    query: 'Rechnung',
    filter: { type: 'not', operand: { type: 'term', text: 'Entwurf' } },
    repository_ids: ['r1'],
    filters: { name: 'Rahmen' },
    offset: 10,
  })
  expect(screen.getByLabelText('Search')).toHaveValue('Rechnung')
  // The term filter and the filters are shown open, so what is applied is visible.
  expect(screen.getByTestId('filter-preview')).toHaveTextContent('Only documents matching: NOT "Entwurf"')
  expect(screen.getByLabelText('Document name contains')).toHaveValue('Rahmen')
})
