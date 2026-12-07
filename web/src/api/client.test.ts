import { ApiError, authMiddleware, onUnauthorized, tokenStore, unwrap } from './client'
import { statusPollInterval, STATUS_POLL_MS } from './queries'

type OnRequest = NonNullable<typeof authMiddleware.onRequest>
type OnResponse = NonNullable<typeof authMiddleware.onResponse>

// The middleware callbacks get more context from openapi-fetch; these tests use only these fields.
function requestHook(request: Request) {
  return (authMiddleware.onRequest as OnRequest)({ request } as Parameters<OnRequest>[0])
}
function responseHook(request: Request, response: Response) {
  return (authMiddleware.onResponse as OnResponse)({ request, response } as Parameters<OnResponse>[0])
}

afterEach(() => sessionStorage.clear())

describe('authMiddleware', () => {
  test('sends the stored token as a bearer header', async () => {
    tokenStore.set('abc')
    const request = (await requestHook(new Request('http://localhost/api/v1/users/me'))) as Request
    expect(request.headers.get('Authorization')).toBe('Bearer abc')
  })

  test('sends no header without a token', async () => {
    const request = (await requestHook(new Request('http://localhost/api/v1/users/me'))) as Request
    expect(request.headers.has('Authorization')).toBe(false)
  })

  test('a 401 ends the session and notifies listeners (expired token, deactivated user)', async () => {
    tokenStore.set('abc')
    const listener = vi.fn()
    const unsubscribe = onUnauthorized(listener)
    await responseHook(new Request('http://localhost/api/v1/search'), new Response(null, { status: 401 }))
    unsubscribe()
    expect(tokenStore.get()).toBeNull()
    expect(listener).toHaveBeenCalledOnce()
  })

  test('a failed login is not treated as a lost session', async () => {
    const listener = vi.fn()
    const unsubscribe = onUnauthorized(listener)
    await responseHook(new Request('http://localhost/api/v1/auth/token'), new Response(null, { status: 401 }))
    unsubscribe()
    expect(listener).not.toHaveBeenCalled()
  })
})

describe('unwrap', () => {
  test('returns the data of a successful response', () => {
    expect(unwrap({ data: { id: 1 }, response: new Response(null, { status: 200 }) })).toEqual({ id: 1 })
  })

  test("throws the API's code and message", () => {
    const call = () =>
      unwrap({
        error: { code: 'forbidden', message: 'Your role does not permit this operation.' },
        response: new Response(null, { status: 403 }),
      })
    expect(call).toThrow(ApiError)
    expect(call).toThrow('Your role does not permit this operation.')
  })

  test('falls back to the status for a response without the error format', () => {
    expect(() => unwrap({ error: 'Bad gateway', response: new Response(null, { status: 502 }) })).toThrow(
      'status 502',
    )
  })
})

describe('statusPollInterval', () => {
  const base = { uploaded_at: '', sha256: '', size_bytes: 1, repository_id: 'r', name: 'n', uploader: { id: 'u', username: 'u' } }

  test('polls while a document is pending or processing', () => {
    expect(statusPollInterval([{ ...base, id: '1', status: 'indexed' }, { ...base, id: '2', status: 'pending' }])).toBe(
      STATUS_POLL_MS,
    )
  })

  test('stops once every document is indexed or failed', () => {
    expect(statusPollInterval([{ ...base, id: '1', status: 'indexed' }, { ...base, id: '2', status: 'failed' }])).toBe(false)
    expect(statusPollInterval(undefined)).toBe(false)
  })
})
