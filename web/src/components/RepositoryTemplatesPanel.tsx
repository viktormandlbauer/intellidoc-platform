import { Alert, Button, Group, Loader, Select, Stack, Switch, Text, Title } from '@mantine/core'
import { notifications } from '@mantine/notifications'
import { IconPlus } from '@tabler/icons-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { api, errorMessage, unwrap, type Repository, type Template } from '../api/client'
import { queryKeys, useGlobalTemplates, useRepositoryTemplates } from '../api/queries'
import { TemplateEditor } from './TemplateEditor'
import { TemplateList } from './TemplateList'

const NO_DEFAULT = ''

/** A repository's templates for its Repo Admins (US-20, REQ-EXT-3): own templates, enabled global
 * templates and the default for uploads. */
export function RepositoryTemplatesPanel({ repository }: { repository: Repository }) {
  const queryClient = useQueryClient()
  const available = useRepositoryTemplates(repository.id)
  const global = useGlobalTemplates()
  const [editing, setEditing] = useState<Template | null>(null)
  const [opened, setOpened] = useState(false)

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: queryKeys.repositoryTemplates(repository.id) })
    await queryClient.invalidateQueries({ queryKey: queryKeys.repository(repository.id) })
  }

  const setEnabled = useMutation({
    mutationFn: async ({ template, enabled }: { template: Template; enabled: boolean }) => {
      const params = { params: { path: { repository_id: repository.id, template_id: template.id } } }
      return enabled
        ? unwrap(await api.PUT('/api/v1/repositories/{repository_id}/templates/{template_id}/enabled', params))
        : unwrap(await api.DELETE('/api/v1/repositories/{repository_id}/templates/{template_id}/enabled', params))
    },
    onSuccess: refresh,
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  const setDefault = useMutation({
    mutationFn: async (templateId: string | null) =>
      unwrap(
        await api.PUT('/api/v1/repositories/{repository_id}/default-template', {
          params: { path: { repository_id: repository.id } },
          body: { template_id: templateId },
        }),
      ),
    onSuccess: async () => {
      await refresh()
      notifications.show({ color: 'green', message: 'Default template saved.' })
    },
    onError: (error) => notifications.show({ color: 'red', message: errorMessage(error) }),
  })

  function edit(template: Template | null) {
    setEditing(template)
    setOpened(true)
  }

  if (available.isPending || global.isPending) return <Loader />
  if (available.isError) return <Alert color="red">{errorMessage(available.error)}</Alert>
  if (global.isError) return <Alert color="red">{errorMessage(global.error)}</Alert>

  const own = available.data.items.filter((t) => t.repository_id === repository.id)
  const enabled = new Set(available.data.enabled_global_template_ids)

  return (
    <Stack maw={1100} gap="lg">
      <Select
        maw={480}
        label="Default template for uploads"
        description="Used when an upload chooses no template; its fields are extracted after indexing."
        data={[
          { value: NO_DEFAULT, label: 'No default' },
          ...available.data.items.map((t) => ({ value: t.id, label: t.name })),
        ]}
        value={available.data.default_template_id ?? NO_DEFAULT}
        onChange={(value) => setDefault.mutate(value === null || value === NO_DEFAULT ? null : value)}
        allowDeselect={false}
        disabled={setDefault.isPending}
      />

      <Stack gap="xs">
        <Group justify="space-between">
          <Title order={4}>Templates of this repository</Title>
          <Button size="xs" leftSection={<IconPlus size={14} />} onClick={() => edit(null)}>
            New template
          </Button>
        </Group>
        <TemplateList templates={own} canManage={() => true} onEdit={edit} />
      </Stack>

      <Stack gap="xs">
        <Title order={4}>Global templates</Title>
        <Text size="sm" c="dimmed">
          Enabled global templates can be chosen in this repository.
        </Text>
        <TemplateList
          templates={global.data}
          canManage={() => false}
          onEdit={edit}
          extraHeader="Enabled"
          extra={(template) => (
            <Switch
              aria-label={`Enable ${template.name}`}
              checked={enabled.has(template.id)}
              disabled={setEnabled.isPending}
              onChange={(event) => setEnabled.mutate({ template, enabled: event.currentTarget.checked })}
            />
          )}
        />
      </Stack>

      <TemplateEditor
        opened={opened}
        onClose={() => setOpened(false)}
        template={editing}
        repositoryId={repository.id}
      />
    </Stack>
  )
}
