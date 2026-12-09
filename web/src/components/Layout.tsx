import { AppShell, Badge, Burger, Group, NavLink, Text, Title } from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'
import {
  IconChartDots3,
  IconFolders,
  IconForms,
  IconLogout,
  IconSearch,
  IconSettings,
  IconUsers,
} from '@tabler/icons-react'
import { Link, Outlet, useLocation } from 'react-router'
import { useAuth, useCurrentUser } from '../auth/useAuth'

export function Layout() {
  const user = useCurrentUser()
  const { logout } = useAuth()
  const location = useLocation()
  const [opened, { toggle, close }] = useDisclosure()

  const links = [
    { to: '/', label: 'Search and ask', icon: IconSearch, active: location.pathname === '/' },
    { to: '/map', label: 'Passage map', icon: IconChartDots3, active: location.pathname === '/map' },
    {
      to: '/repositories',
      label: 'Repositories',
      icon: IconFolders,
      active: location.pathname.startsWith('/repositories'),
    },
    { to: '/templates', label: 'Templates', icon: IconForms, active: location.pathname === '/templates' },
    ...(user.is_global_admin
      ? [
          { to: '/users', label: 'Users', icon: IconUsers, active: location.pathname === '/users' },
          { to: '/settings', label: 'Settings', icon: IconSettings, active: location.pathname === '/settings' },
        ]
      : []),
  ]

  return (
    <AppShell
      header={{ height: 56 }}
      navbar={{ width: 240, breakpoint: 'sm', collapsed: { mobile: !opened } }}
      padding="md"
    >
      <AppShell.Header>
        <Group h="100%" px="md" justify="space-between">
          <Group gap="sm">
            <Burger opened={opened} onClick={toggle} hiddenFrom="sm" size="sm" aria-label="Menu" />
            <Title order={4}>IntelliDoc</Title>
          </Group>
          <Group gap="xs">
            <Text size="sm">{user.username}</Text>
            {user.is_global_admin && (
              <Badge variant="light" size="sm">
                Global Admin
              </Badge>
            )}
          </Group>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="xs">
        <AppShell.Section grow>
          {links.map((link) => (
            <NavLink
              key={link.to}
              component={Link}
              to={link.to}
              label={link.label}
              leftSection={<link.icon size={18} stroke={1.5} />}
              active={link.active}
              onClick={close}
            />
          ))}
        </AppShell.Section>
        <AppShell.Section>
          <NavLink
            component="button"
            label="Log out"
            leftSection={<IconLogout size={18} stroke={1.5} />}
            onClick={logout}
          />
        </AppShell.Section>
      </AppShell.Navbar>

      <AppShell.Main>
        <Outlet />
      </AppShell.Main>
    </AppShell>
  )
}
