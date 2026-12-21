import { ThemeIcon, Title } from '@mantine/core'

export function StepTitle({ step, children }: { step: number; children: string }) {
  return (
    <Title order={4} display="flex" style={{ alignItems: 'center', gap: 'var(--mantine-spacing-xs)' }}>
      <ThemeIcon component="span" variant="light" size={24} radius="sm" fz="sm" fw={600}>
        {step}
      </ThemeIcon>
      {children}
    </Title>
  )
}
