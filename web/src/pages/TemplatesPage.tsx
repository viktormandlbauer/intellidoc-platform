import { Alert, Button, Group, Loader, Stack, Text, Title } from '@mantine/core'
import { IconPlus } from '@tabler/icons-react'
import { useState } from 'react'
import { errorMessage, type Template } from '../api/client'
import { useGlobalTemplates } from '../api/queries'
import { useCurrentUser } from '../auth/useAuth'
import { TemplateEditor } from '../components/TemplateEditor'
import { TemplateList } from '../components/TemplateList'

/** Global extraction templates (US-20): listed for every user, managed by Global Admins. */
export function TemplatesPage() {
  const user = useCurrentUser()
  const templates = useGlobalTemplates()
  const [editing, setEditing] = useState<Template | null>(null)
  const [opened, setOpened] = useState(false)

  function edit(template: Template | null) {
    setEditing(template)
    setOpened(true)
  }

  return (
    <Stack maw={1100}>
      <Group justify="space-between">
        <Title order={2}>Extraction templates</Title>
        {user.is_global_admin && (
          <Button leftSection={<IconPlus size={16} />} onClick={() => edit(null)}>
            New global template
          </Button>
        )}
      </Group>
      <Text c="dimmed" size="sm">
        A template names the fields to extract from documents of a kind, e.g. invoice number, total and date of an
        invoice. Global templates are available in every repository that enables them; Repo Admins add templates of
        their own in the repository's settings.
      </Text>
      {templates.isPending && <Loader />}
      {templates.isError && <Alert color="red">{errorMessage(templates.error)}</Alert>}
      {templates.data && (
        <TemplateList templates={templates.data} canManage={() => user.is_global_admin} onEdit={edit} />
      )}
      <TemplateEditor opened={opened} onClose={() => setOpened(false)} template={editing} repositoryId={null} />
    </Stack>
  )
}
