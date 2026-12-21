import {
  Button,
  createTheme,
  Modal,
  MultiSelect,
  Pagination,
  rem,
  Select,
  Table,
  Tooltip,
  type CSSVariablesResolver,
} from '@mantine/core'

const clearButtonProps = { 'aria-label': 'Clear selection', 'aria-hidden': false, tabIndex: 0 }

export const theme = createTheme({
  primaryColor: 'emerald',
  // Keep the midtone for accents. Filled controls need darker shades behind white text.
  primaryShade: { light: 7, dark: 6 },
  colors: {
    emerald: [
      '#effbf6', '#dcf7ec', '#b2efd9', '#77e2bb', '#3bd29f',
      '#10b981', '#05825f', '#047857', '#056347', '#084e3c',
    ],
    gray: [
      '#f6f7f9', '#eef1f4', '#e7eaee', '#dfe3e8', '#cbd1d9',
      '#949eaa', '#647182', '#445062', '#303b4b', '#192331',
    ],
    dark: [
      '#e5e9ef', '#c5cdd7', '#a6b0bd', '#838f9f', '#464f5c',
      '#353e49', '#29313b', '#202730', '#1a2028', '#141920',
    ],
  },
  black: '#192331',
  defaultRadius: 'md',
  cursorType: 'pointer',
  respectReducedMotion: true,
  headings: {
    fontWeight: '600',
    sizes: {
      h2: { fontSize: rem(24), lineHeight: '1.35', fontWeight: '700' },
      h3: { fontSize: rem(20) },
      h4: { fontSize: rem(17) },
    },
  },
  shadows: {
    xs: '0 1px 3px rgb(15 23 42 / 5%)',
    sm: '0 2px 4px rgb(15 23 42 / 4%), 0 6px 16px rgb(15 23 42 / 6%)',
    md: '0 4px 20px rgb(15 23 42 / 12%)',
  },
  components: {
    Button: Button.extend({ defaultProps: { variant: 'filled' } }),
    Table: Table.extend({ defaultProps: { horizontalSpacing: 'md', verticalSpacing: 'xs' } }),
    Pagination: Pagination.extend({
      defaultProps: {
        layout: 'responsive',
        getControlProps: (control) => ({ 'aria-label': `Go to ${control} page` }),
      },
    }),
    Select: Select.extend({ defaultProps: { clearButtonProps } }),
    MultiSelect: MultiSelect.extend({ defaultProps: { clearButtonProps } }),
    Tooltip: Tooltip.extend({
      defaultProps: { events: { hover: true, focus: true, touch: false }, multiline: true, maw: 'min(20rem, 90vw)' },
    }),
    Modal: Modal.extend({
      defaultProps: { padding: 'lg', shadow: 'md', closeButtonProps: { 'aria-label': 'Close dialog' } },
    }),
  },
})

// Keep the body colour for Mantine's Paper, portal and overlay surfaces.
export const cssVariablesResolver: CSSVariablesResolver = ({ colors }) => ({
  variables: {
    '--app-surface': 'var(--mantine-color-body)',
    '--app-hover': 'var(--mantine-color-default-hover)',
    '--app-focus': 'var(--mantine-color-anchor)',
  },
  light: {
    '--app-canvas': colors.gray[0],
    '--app-subtle': colors.gray[0],
    '--app-border': colors.gray[3],
    '--mantine-color-placeholder': colors.gray[6],
    '--mantine-color-error': colors.red[9],
    '--mantine-color-default-hover': colors.gray[1],
    '--mantine-color-emerald-light-color': colors.emerald[8],
    '--mantine-color-green-light-color': '#206b38',
    '--mantine-color-yellow-light-color': '#805408',
    '--mantine-color-orange-light-color': '#913d04',
    '--mantine-color-red-light-color': '#ad2222',
  },
  dark: {
    '--app-canvas': colors.dark[9],
    '--app-subtle': colors.dark[8],
    '--app-border': colors.dark[5],
    '--mantine-color-placeholder': colors.dark[2],
    '--mantine-color-error': colors.red[4],
    '--mantine-color-gray-light': colors.dark[5],
    '--mantine-color-gray-light-color': colors.dark[1],
    '--mantine-color-gray-light-hover': colors.dark[4],
    '--mantine-color-red-light-color': colors.red[3],
    '--mantine-color-emerald-light': '#143d35',
    '--mantine-color-emerald-light-hover': '#164c40',
    '--mantine-color-emerald-light-color': colors.emerald[3],
  },
})
