import { notifications } from '@mantine/notifications'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { api, errorMessage, unwrap, type Context } from '../api/client'
import { queryKeys } from '../api/queries'

/** Puts a changed context into the cache and refreshes the list (names, counts, order). */
function useStoreContext() {
  const queryClient = useQueryClient()
  return (context: Context) => {
    queryClient.setQueryData(queryKeys.context(context.id), context)
    void queryClient.invalidateQueries({ queryKey: queryKeys.contexts, exact: true })
  }
}

function showError(error: unknown) {
  notifications.show({ color: 'red', message: errorMessage(error) })
}

export function useCreateContext(onCreated: (context: Context) => void) {
  const store = useStoreContext()
  return useMutation({
    mutationFn: async ({ name, documentIds = [] }: { name: string; documentIds?: string[] }) =>
      unwrap(await api.POST('/api/v1/contexts', { body: { name, document_ids: documentIds } })),
    onSuccess: (context) => {
      store(context)
      onCreated(context)
    },
    onError: showError,
  })
}

export function useRenameContext(contextId: string) {
  const store = useStoreContext()
  return useMutation({
    mutationFn: async (name: string) =>
      unwrap(
        await api.PATCH('/api/v1/contexts/{context_id}', {
          params: { path: { context_id: contextId } },
          body: { name },
        }),
      ),
    onSuccess: store,
    onError: showError,
  })
}

export function useDeleteContext(onDeleted: () => void) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (contextId: string) =>
      unwrap(
        await api.DELETE('/api/v1/contexts/{context_id}', { params: { path: { context_id: contextId } } }),
      ),
    onSuccess: (_, contextId) => {
      queryClient.removeQueries({ queryKey: queryKeys.context(contextId) })
      void queryClient.invalidateQueries({ queryKey: queryKeys.contexts, exact: true })
      onDeleted()
    },
    onError: showError,
  })
}

/** Adds a single passage to the context or removes it (REQ-CTX-5). */
export function useToggleContextPassage(contextId: string | null) {
  const store = useStoreContext()
  return useMutation({
    mutationFn: async ({ passageId, selected }: { passageId: string; selected: boolean }) => {
      const params = { path: { context_id: contextId!, passage_id: passageId } }
      return unwrap(
        selected
          ? await api.PUT('/api/v1/contexts/{context_id}/passages/{passage_id}', { params })
          : await api.DELETE('/api/v1/contexts/{context_id}/passages/{passage_id}', { params }),
      )
    },
    onSuccess: store,
    onError: showError,
  })
}

/** Adds a document to the context or removes it (REQ-CTX-2). */
export function useToggleContextDocument(contextId: string | null) {
  const store = useStoreContext()
  return useMutation({
    mutationFn: async ({ documentId, selected }: { documentId: string; selected: boolean }) => {
      const params = { path: { context_id: contextId!, document_id: documentId } }
      return unwrap(
        selected
          ? await api.PUT('/api/v1/contexts/{context_id}/documents/{document_id}', { params })
          : await api.DELETE('/api/v1/contexts/{context_id}/documents/{document_id}', { params }),
      )
    },
    onSuccess: store,
    onError: showError,
  })
}
