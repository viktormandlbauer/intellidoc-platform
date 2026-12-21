import { Paper, Table, type TableProps } from '@mantine/core'
import type { ReactNode } from 'react'

interface TablePanelProps extends Pick<TableProps, 'striped' | 'fz'> {
  label: string
  minWidth: number
  children: ReactNode
}

/** Keep wide tables scrollable by keyboard without widening the page. */
export function TablePanel({ label, minWidth, children, ...tableProps }: TablePanelProps) {
  return (
    <Paper
      component={Table.ScrollContainer}
      withBorder
      type="native"
      minWidth={minWidth}
      role="region"
      aria-label={label}
      tabIndex={0}
      className="mantine-focus-auto"
    >
      <Table highlightOnHover {...tableProps}>
        {children}
      </Table>
    </Paper>
  )
}
