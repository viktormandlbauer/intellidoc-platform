import { Alert, Anchor, Badge, Group, Loader, Stack, Tabs, Text, Title } from '@mantine/core'
import { IconArrowLeft } from '@tabler/icons-react'
import { Link, useParams } from 'react-router'
import { errorMessage } from '../api/client'
import { useRepository } from '../api/queries'
import { canManageRepository, ROLE_LABELS } from '../auth/permissions'
import { DocumentsPanel } from '../components/DocumentsPanel'
import { MembersPanel } from '../components/MembersPanel'
import { RepositorySettingsPanel } from '../components/RepositorySettingsPanel'
import { RepositoryTemplatesPanel } from '../components/RepositoryTemplatesPanel'
import classes from './RepositoryPage.module.css'

export function RepositoryPage() {
  const { repositoryId = '' } = useParams()
  const repository = useRepository(repositoryId)

  if (repository.isPending) return <Loader />
  if (repository.isError) {
    return (
      <Stack maw={900}>
        <BackLink />
        <Alert color="red">{errorMessage(repository.error)}</Alert>
      </Stack>
    )
  }

  const { data } = repository
  const manage = canManageRepository(data.role)

  return (
    <Stack maw={1100}>
      <BackLink />
      <Group gap="sm">
        <Title order={2}>{data.name}</Title>
        <Badge variant="default" size="sm">{ROLE_LABELS[data.role]}</Badge>
      </Group>
      <Tabs defaultValue="documents" keepMounted={false}>
        <Tabs.List aria-label="Repository" className={classes.tabs}>
          <Tabs.Tab value="documents">Documents</Tabs.Tab>
          {manage && <Tabs.Tab value="members">Members</Tabs.Tab>}
          {manage && <Tabs.Tab value="templates">Templates</Tabs.Tab>}
          {manage && <Tabs.Tab value="settings">Settings</Tabs.Tab>}
        </Tabs.List>
        <Tabs.Panel value="documents" pt="md">
          <DocumentsPanel repository={data} />
        </Tabs.Panel>
        {manage && (
          <Tabs.Panel value="members" pt="md">
            <MembersPanel repositoryId={data.id} />
          </Tabs.Panel>
        )}
        {manage && (
          <Tabs.Panel value="templates" pt="md">
            <RepositoryTemplatesPanel repository={data} />
          </Tabs.Panel>
        )}
        {manage && (
          <Tabs.Panel value="settings" pt="md">
            <RepositorySettingsPanel repository={data} />
          </Tabs.Panel>
        )}
      </Tabs>
    </Stack>
  )
}

function BackLink() {
  return (
    <Anchor component={Link} to="/repositories" size="sm" w="fit-content">
      <Group gap={4}>
        <IconArrowLeft size={14} />
        <Text inherit>All repositories</Text>
      </Group>
    </Anchor>
  )
}
