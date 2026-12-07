import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, onUnauthorized, tokenStore, unwrap } from '../api/client'
import { AuthContext, type AuthState } from './useAuth'

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [token, setToken] = useState<string | null>(() => tokenStore.get())

  const logout = useCallback(() => {
    tokenStore.clear()
    setToken(null)
    queryClient.clear()
  }, [queryClient])

  // Any 401 ends the session: the token expired or the user was deactivated (AC-2.3).
  useEffect(() => onUnauthorized(logout), [logout])

  const me = useQuery({
    queryKey: ['me', token],
    enabled: token !== null,
    queryFn: async () => unwrap(await api.GET('/api/v1/users/me')),
    staleTime: Infinity,
    retry: false,
  })

  const login = useCallback(
    async (username: string, password: string) => {
      const result = await api.POST('/api/v1/auth/token', {
        body: { username, password },
        // OAuth2 password flow: the API expects a form, not JSON.
        bodySerializer: (body) => new URLSearchParams(body as Record<string, string>),
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      })
      const { access_token } = unwrap(result)
      queryClient.clear()
      tokenStore.set(access_token)
      setToken(access_token)
    },
    [queryClient],
  )

  const value = useMemo<AuthState>(
    () => ({
      user: token !== null ? (me.data ?? null) : null,
      loading: token !== null && me.isPending,
      login,
      logout,
    }),
    [token, me.data, me.isPending, login, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
