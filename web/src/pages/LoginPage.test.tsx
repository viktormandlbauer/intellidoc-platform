import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { App } from '../App'
import { AuthProvider } from '../auth/AuthContext'

// Made-up values for the mocked API; no real account. The expected form body is built from them,
// so the test holds no credential-looking literal.
const TEST_USER = 'alice'
const TEST_SECRET = 'not a real secret'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function renderApp() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <MantineProvider defaultColorScheme="auto">
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={['/']}>
            <App />
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    </MantineProvider>,
  )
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
  sessionStorage.clear()
  localStorage.clear()
})

test('logs in with a form post and shows the app', async () => {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const request = input as Request
    if (request.url.endsWith('/api/v1/auth/token')) {
      expect(request.method).toBe('POST')
      expect(await request.text()).toBe(new URLSearchParams({ username: TEST_USER, password: TEST_SECRET }).toString())
      return json({ access_token: 'token-1', token_type: 'bearer', expires_in: 3600 })
    }
    if (request.url.endsWith('/api/v1/users/me')) {
      expect(request.headers.get('Authorization')).toBe('Bearer token-1')
      return json({ id: 'u1', username: 'alice', active: true, is_global_admin: false })
    }
    if (request.url.includes('/api/v1/repositories')) {
      return json({ items: [], total: 0, offset: 0, limit: 200 })
    }
    return json({ code: 'not_found', message: 'Not found' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)

  renderApp()
  await userEvent.type(await screen.findByLabelText('Username'), TEST_USER)
  await userEvent.type(screen.getByLabelText('Password'), TEST_SECRET)
  await userEvent.click(screen.getByRole('button', { name: 'Log in' }))

  expect(await screen.findByRole('heading', { name: 'Search and ask' })).toBeInTheDocument()
  expect(screen.getByText('alice')).toBeInTheDocument()
  expect(screen.queryByText('Users')).not.toBeInTheDocument()
})

test("shows the API's message when the login fails", async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => json({ code: 'invalid_credentials', message: 'Invalid username or password.' }, 401)),
  )

  renderApp()
  await userEvent.type(await screen.findByLabelText('Username'), TEST_USER)
  await userEvent.type(screen.getByLabelText('Password'), 'not the right one')
  await userEvent.click(screen.getByRole('button', { name: 'Log in' }))

  expect(await screen.findByText('Invalid username or password.')).toBeInTheDocument()
})

test('starts with the system theme and remembers a keyboard change on the next visit', async () => {
  const matchMedia = window.matchMedia
  vi.stubGlobal('matchMedia', (query: string) => ({
    ...matchMedia(query),
    matches: query === '(prefers-color-scheme: dark)',
  }))
  const user = userEvent.setup()
  const firstVisit = renderApp()
  const toggle = await screen.findByRole('button', { name: 'Switch to light mode' })
  expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'dark')
  toggle.focus()
  await user.keyboard('{Enter}')
  expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'light')
  firstVisit.unmount()

  renderApp()
  expect(await screen.findByRole('button', { name: 'Switch to dark mode' })).toBeVisible()
  expect(document.documentElement).toHaveAttribute('data-mantine-color-scheme', 'light')
})
