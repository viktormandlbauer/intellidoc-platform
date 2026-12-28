import { Center, Loader } from '@mantine/core'
import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router'
import { useAuth } from './auth/useAuth'
import { Layout } from './components/Layout'
import { FindPage } from './pages/FindPage'
import { LoginPage } from './pages/LoginPage'
import { MapPage } from './pages/MapPage'
import { RepositoriesPage } from './pages/RepositoriesPage'
import { RepositoryPage } from './pages/RepositoryPage'
import { TemplatesPage } from './pages/TemplatesPage'
import { SettingsPage } from './pages/SettingsPage'
import { UsersPage } from './pages/UsersPage'

const DocumentViewerPage = lazy(() =>
  import('./pages/DocumentViewerPage').then((module) => ({ default: module.DocumentViewerPage })),
)

export function App() {
  const { user, loading } = useAuth()
  const location = useLocation()

  if (loading) {
    return (
      <Center h="100vh">
        <Loader />
      </Center>
    )
  }

  if (user === null) {
    return (
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="*"
          element={<Navigate to="/login" replace state={{ from: location.pathname + location.search }} />}
        />
      </Routes>
    )
  }

  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<FindPage />} />
        <Route path="map" element={<MapPage />} />
        <Route path="repositories" element={<RepositoriesPage />} />
        <Route path="repositories/:repositoryId" element={<RepositoryPage />} />
        <Route path="templates" element={<TemplatesPage />} />
        <Route
          path="documents/:documentId"
          element={
            <Suspense fallback={<Loader />}>
              <DocumentViewerPage />
            </Suspense>
          }
        />
        {user.is_global_admin && <Route path="users" element={<UsersPage />} />}
        {user.is_global_admin && <Route path="settings" element={<SettingsPage />} />}
      </Route>
      <Route path="/login" element={<Navigate to="/" replace />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
