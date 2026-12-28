import createClient, { type Middleware } from 'openapi-fetch'
import type { components, paths } from './schema'

export type Schemas = components['schemas']
export type User = Schemas['UserResponse']
export type Repository = Schemas['RepositoryResponse']
export type Member = Schemas['MemberResponse']
export type DocumentInfo = Schemas['DocumentResponse']
export type Role = Schemas['Role']
export type ProcessingStatus = Schemas['ProcessingStatus']
export type SearchHit = Schemas['SearchHitResponse']
export type AnswerResponse = Schemas['AnswerResponse']
export type AnswerSource = Schemas['AnswerSourceResponse']
export type SearchRequest = Schemas['SearchRequest']
export type SearchResponse = Schemas['SearchResponse']
export type SearchFilters = Schemas['SearchFilters']
export type MatchKind = Schemas['MatchKind']
export type Facets = Schemas['FacetsResponse']
export type Context = Schemas['ContextResponse']
export type ContextSummary = Schemas['ContextSummaryResponse']
export type ContextDocument = Schemas['ContextDocumentResponse']
export type ContextPassage = Schemas['ContextPassageResponse']
export type Template = Schemas['TemplateResponse']
export type TemplateBody = Schemas['TemplateBody']
export type TemplateFieldBody = Schemas['TemplateFieldBody']
export type FieldType = Schemas['FieldType']
export type FieldOperator = Schemas['FieldOperator']
export type FieldCondition = Schemas['FieldConditionBody']
export type FieldFacet = Schemas['FieldFacetResponse']
export type RepositoryTemplates = Schemas['RepositoryTemplatesResponse']
export type ProviderState = Schemas['ProviderResponse']
export type ModelProvider = Schemas['ModelProvider']
export type DocumentFields = Schemas['DocumentFieldsResponse']
export type ExtractionStatus = Schemas['ExtractionStatus']

const TOKEN_KEY = 'intellidoc.token'

// The token lives in sessionStorage: a reload keeps the user logged in, closing the tab does not
// (ADR-0013). There is no refresh token; the API answers 401 once it expires (ADR-0004).
export const tokenStore = {
  get: (): string | null => sessionStorage.getItem(TOKEN_KEY),
  set: (token: string): void => sessionStorage.setItem(TOKEN_KEY, token),
  clear: (): void => sessionStorage.removeItem(TOKEN_KEY),
}

type UnauthorizedListener = () => void
const unauthorizedListeners = new Set<UnauthorizedListener>()

/** Registers a callback for any 401 response: expired token, deactivated user (AC-2.3). */
export function onUnauthorized(listener: UnauthorizedListener): () => void {
  unauthorizedListeners.add(listener)
  return () => unauthorizedListeners.delete(listener)
}

export const authMiddleware: Middleware = {
  onRequest({ request }) {
    const token = tokenStore.get()
    if (token !== null) {
      request.headers.set('Authorization', `Bearer ${token}`)
    }
    return request
  },
  onResponse({ request, response }) {
    // A failed login also returns 401; it is not a lost session.
    if (response.status === 401 && !request.url.endsWith('/auth/token')) {
      tokenStore.clear()
      unauthorizedListeners.forEach((listener) => listener())
    }
    return response
  },
}

export const api = createClient<paths>({
  // Same origin as the page: the Vite dev server or the reverse proxy forwards /api (ADR-0013).
  baseUrl: window.location.origin,
  // Looked up on each call rather than bound once, so tests can replace fetch.
  fetch: (request) => globalThis.fetch(request),
})
api.use(authMiddleware)

/** An error response of the API in its one JSON format (NFR-8). */
export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

function isErrorResponse(value: unknown): value is Schemas['ErrorResponse'] {
  return (
    typeof value === 'object' &&
    value !== null &&
    typeof (value as Record<string, unknown>).code === 'string' &&
    typeof (value as Record<string, unknown>).message === 'string'
  )
}

/** Turns an openapi-fetch result into its data, or throws an ApiError with the API's message. */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok) {
    const { status } = result.response
    if (isErrorResponse(result.error)) {
      throw new ApiError(status, result.error.code, result.error.message)
    }
    throw new ApiError(status, 'unexpected_response', `The server answered with status ${status}.`)
  }
  return result.data as T
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Something went wrong.'
}

/** Fetches a document's original with the bearer token; a plain link cannot send the header. */
export async function fetchDocumentContent(documentId: string): Promise<Blob> {
  const result = await api.GET('/api/v1/documents/{document_id}/content', {
    params: { path: { document_id: documentId } },
    parseAs: 'blob',
  })
  return unwrap(result)
}
export type PassageMap = Schemas['MapResponse']
export type MapPassage = Schemas['MapPassageResponse']
export type MapQuestion = Schemas['MapQuestionResponse']
