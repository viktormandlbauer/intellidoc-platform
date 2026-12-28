import { createContext, useContext } from 'react'
import type { User } from '../api/client'

export interface AuthState {
  /** The logged-in user, or null before login or after a 401. */
  user: User | null
  /** True while the user of a stored token is being loaded. */
  loading: boolean
  login: (username: string, password: string) => Promise<void>
  logout: () => void
}

export const AuthContext = createContext<AuthState | null>(null)

export function useAuth(): AuthState {
  const context = useContext(AuthContext)
  if (context === null) throw new Error('useAuth is used outside AuthProvider.')
  return context
}

/** The logged-in user; only for pages that are shown after login. */
export function useCurrentUser(): User {
  const { user } = useAuth()
  if (user === null) throw new Error('useCurrentUser is used without a logged-in user.')
  return user
}
