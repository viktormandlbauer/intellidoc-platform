import { AppShell, Badge, Burger, Flex, Group, NavLink, Stack, Text, Title, useMatches } from '@mantine/core'
import { useDisclosure } from '@mantine/hooks'
import {
  IconChartDots3,
  IconFolders,
  IconForms,
  IconLogout,
  IconSearch,
  IconSettings,
  IconUserCircle,
  IconUsers,
  IconUserShield,
} from '@tabler/icons-react'
import { Link, Outlet, useLocation } from 'react-router'
import { useAuth, useCurrentUser } from '../auth/useAuth'
import classes from './Layout.module.css'
import { ThemeToggle } from './ThemeToggle'

export function Layout() {
  const user = useCurrentUser()
  const RoleIcon = user.is_global_admin ? IconUserShield : IconUserCircle
  const { logout } = useAuth()
  const location = useLocation()
  const mobile = useMatches({ base: true, sm: false })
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
      padding={{ base: 'sm', xs: 'md', md: 'lg' }}
      classNames={classes}
    >
      <AppShell.Header>
        <Group h="100%" px={{ base: 'sm', xs: 'lg' }} gap={8} justify="space-between" wrap="nowrap">
          <Flex gap={{ base: 6, xs: 'xs' }} align="center" style={{ flexShrink: 0 }}>
            <Burger
              opened={opened}
              onClick={toggle}
              hiddenFrom="sm"
              size="sm"
              aria-label="Menu"
              aria-expanded={opened}
            />
            <img src="/favicon.svg" width={28} height={28} alt="" />
            <Title order={4} size="h3" fw={700}>
              IntelliDoc
            </Title>
          </Flex>
          <Flex gap={{ base: 6, xs: 'sm' }} align="center" miw={0}>
            <div className={classes.account}>
              <Group gap={6} wrap="nowrap" miw={0} maw="100%">
                <RoleIcon
                  size={20}
                  stroke={1.7}
                  color={user.is_global_admin ? 'var(--mantine-color-anchor)' : 'var(--mantine-color-dimmed)'}
                  style={{ flexShrink: 0 }}
                  aria-hidden
                />
                <Text size="sm" fw={500} truncate title={user.username}>
                  {user.username}
                </Text>
              </Group>
              {user.is_global_admin && (
                <Badge variant="light" color="gray" size="sm" tt="none" px={6}>
                  Global Admin
                </Badge>
              )}
            </div>
            <ThemeToggle />
          </Flex>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar p="sm" aria-label="Main navigation" inert={mobile && !opened}>
        <AppShell.Section grow component={Stack} gap={4}>
          {links.map((link) => (
            <NavLink
              key={link.to}
              className={classes.link}
              aria-current={link.active ? 'page' : undefined}
              component={Link}
              to={link.to}
              label={link.label}
              leftSection={<link.icon size={19} stroke={1.7} aria-hidden />}
              active={link.active}
              onClick={close}
            />
          ))}
        </AppShell.Section>
        <AppShell.Section className={classes.footer}>
          <NavLink
            component="button"
            className={classes.link}
            label="Log out"
            leftSection={<IconLogout size={19} stroke={1.7} aria-hidden />}
            onClick={logout}
          />
        </AppShell.Section>
      </AppShell.Navbar>

      <AppShell.Main inert={mobile && opened}>
        <Outlet />
      </AppShell.Main>
    </AppShell>
  )
}
