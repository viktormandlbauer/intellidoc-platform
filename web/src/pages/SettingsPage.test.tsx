import { MantineProvider } from '@mantine/core'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ProviderState } from '../api/client'
import { SettingsPage } from './SettingsPage'

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

const LOCAL: ProviderState = {
  provider: 'local',
  updated_by: null,
  updated_at: '2026-12-01T09:30:00Z',
  local: { model: 'qwen3-4b-instruct-2507', host: 'answer-model' },
  external: { model: 'mistral-small', host: 'api.deepinfra.com' },
}

type Purpose = 'answer' | 'extraction'

function renderPage(initial: Partial<Record<Purpose, ProviderState>> = {}) {
  const states: Record<Purpose, ProviderState> = { answer: LOCAL, extraction: LOCAL, ...initial }
  const changes: { purpose: Purpose; body: unknown }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const request = input as Request
      const purpose: Purpose = request.url.endsWith('/extraction-provider') ? 'extraction' : 'answer'
      if (request.method === 'PUT') {
        const body = (await request.json()) as { provider: ProviderState['provider'] }
        changes.push({ purpose, body })
        states[purpose] = { ...states[purpose], provider: body.provider, updated_by: 'admin-id' }
      }
      return json(states[purpose])
    }),
  )
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <MantineProvider env="test">
      <QueryClientProvider client={queryClient}>
        <SettingsPage />
      </QueryClientProvider>
    </MantineProvider>,
  )
  return changes
}

async function card(name: string) {
  return within(await screen.findByRole('region', { name }))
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

test('enables the external provider for answers only after confirming what leaves the server', async () => {
  const user = userEvent.setup()
  const changes = renderPage()
  const answers = await card('Answers')

  expect(await answers.findByText(/No question or passage leaves the server/)).toBeInTheDocument()
  await user.click(answers.getByRole('button', { name: 'Enable external provider' }))
  expect(changes).toEqual([])
  expect(await screen.findByText(/data processing agreement/)).toBeInTheDocument()

  await user.click(screen.getByRole('button', { name: 'Send passages to the external provider' }))

  expect(changes).toEqual([{ purpose: 'answer', body: { provider: 'external' } }])
  expect(await answers.findByRole('button', { name: 'Use the local model' })).toBeInTheDocument()
  expect(answers.getByText(/Using mistral-small at api\.deepinfra\.com/)).toBeInTheDocument()
})

test('enables extraction separately and names the document text it sends', async () => {
  const user = userEvent.setup()
  const changes = renderPage()
  const extraction = await card('Field extraction')

  await user.click(await extraction.findByRole('button', { name: 'Enable external provider' }))
  expect(await screen.findByText(/first pages of every document with a template/)).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: 'Send document text to the external provider' }))

  expect(changes).toEqual([{ purpose: 'extraction', body: { provider: 'external' } }])
  expect(await extraction.findByRole('button', { name: 'Use the local model' })).toBeInTheDocument()
  const answers = await card('Answers')
  expect(answers.getByRole('button', { name: 'Enable external provider' })).toBeInTheDocument()
})

test('switches back to the local model at once', async () => {
  const user = userEvent.setup()
  const changes = renderPage({ answer: { ...LOCAL, provider: 'external', updated_by: 'admin-id' } })
  const answers = await card('Answers')

  await user.click(await answers.findByRole('button', { name: 'Use the local model' }))

  expect(changes).toEqual([{ purpose: 'answer', body: { provider: 'local' } }])
  expect(await answers.findByRole('button', { name: 'Enable external provider' })).toBeInTheDocument()
})

test('cannot enable an external provider the operator has not configured', async () => {
  renderPage({ extraction: { ...LOCAL, external: null } })
  const extraction = await card('Field extraction')

  expect(await extraction.findByRole('button', { name: 'Enable external provider' })).toBeDisabled()
  expect(extraction.getByText(/No external provider is configured/)).toBeInTheDocument()
})
