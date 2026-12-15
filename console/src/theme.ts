// The console's look: one light theme, a teal brand with a yellow highlight, Public Sans,
// pill buttons and fields, pastel figure tiles and a 4 px spacing grid.
// Values come from the approved style guide; pages keep Mantine components and only
// their styling changes here.
import {
  ActionIcon,
  Alert,
  Autocomplete,
  Badge,
  Button,
  Card,
  createTheme,
  Drawer,
  InputWrapper,
  Menu,
  Modal,
  MultiSelect,
  NumberInput,
  Paper,
  PasswordInput,
  Popover,
  Progress,
  rem,
  SegmentedControl,
  Select,
  Table,
  Tabs,
  Textarea,
  TextInput,
  ThemeIcon,
  Tooltip,
  type CSSVariablesResolver,
  type MantineColorsTuple,
} from "@mantine/core";

/** Neutrals. 1 is the page, 3 card borders, 4 input borders, 6 muted text (passes 4.5:1 on
 * white and on the mint page), 7 body text. */
const gray: MantineColorsTuple = [
  "#F7F9FA",
  "#F1F4F6",
  "#EAEEF1",
  "#E5E8EB",
  "#CBD2D9",
  "#919EAB",
  "#5B6670",
  "#495057",
  "#343A40",
  "#212529",
];

/** The brand: teal. Mantine's "indigo" is replaced by it, so every primary button, link,
 * focus ring and chart colour follows. 8 is the main colour. */
const brand: MantineColorsTuple = [
  "#E6F5F3",
  "#D2EEEA",
  "#B0E0DA",
  "#86CEC6",
  "#5BB9AF",
  "#34A398",
  "#1B948A",
  "#0E8A80",
  "#088178",
  "#056D6E",
];

/** Design tokens used by the console's own components (also available as CSS variables). */
export const C = {
  page: "#EBF8F1",
  surface: "#FFFFFF",
  subtle: "#F7F9FA",
  line: "#E5E8EB",
  lineSoft: "#EEF1F3",
  control: "#CBD2D9",
  muted: "#5B6670",
  secondary: "#495057",
  body: "#495057",
  heading: "#212529",
  accent: "#088178",
  accentHover: "#056D6E",
  accentSoft: "#E1F3F0",
  accentTrack: "#BFE5DF",
  /** The yellow highlight: menu group names, the summary band, buttons on the dark menu. */
  lime: "#FFE16A",
  nav: "#04535C",
  navActive: "#056D6E",
  chart: "#088178",
  chartHover: "#056D6E",
  spark: "#919EAB",
  other: "#919EAB",
} as const;

/** Status tones: text on a soft background, plus a stronger fill for meters and marks.
 * A status colour is always shown with an icon and words, never on its own. */
export const TONES = {
  good: { text: "#006C10", bg: "#E9F7EC", fill: "#0AAC23", track: "#D7F0DC" },
  info: { text: "#1D4F91", bg: "#E8F1FD", fill: "#2F6FDB", track: "#D9E8FB" },
  warn: { text: "#8A5A00", bg: "#FFF4DB", fill: "#FBB315", track: "#FFF4DB" },
  serious: { text: "#9C3B00", bg: "#FFEFE3", fill: "#F47230", track: "#FFE3CF" },
  crit: { text: "#B42318", bg: "#FDECEC", fill: "#DC3C3D", track: "#FDECEC" },
  neutral: { text: "#495057", bg: "#EEF1F3", fill: "#919EAB", track: "#EEF1F3" },
  violet: { text: "#5B3CC4", bg: "#F1EEFF", fill: "#6A4CE2", track: "#E5DFFF" },
} as const;
export type Tone = keyof typeof TONES;

/** Chart colours, always used in this order (checked for colour-blind readers). Charts of
 * parts of a whole use the first four and group the rest as "Other" in C.other. */
export const SERIES = ["#088178", "#F2A600", "#2F6FDB", "#7A5AF0", "#E5604D", "#34A398", "#E76FA6", "#919EAB"];

export const theme = createTheme({
  primaryColor: "indigo",
  primaryShade: { light: 8, dark: 6 },
  colors: { gray, indigo: brand },
  black: C.heading,
  white: C.surface,
  fontFamily: '"Public Sans Variable", "Public Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  fontFamilyMonospace: 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
  fontSizes: { xs: rem(12), sm: rem(14), md: rem(14), lg: rem(16), xl: rem(18) },
  lineHeights: { xs: "1.34", sm: "1.43", md: "1.43", lg: "1.5", xl: "1.56" },
  headings: {
    fontFamily: '"Public Sans Variable", "Public Sans", system-ui, sans-serif',
    fontWeight: "700",
    sizes: {
      h1: { fontSize: rem(30), lineHeight: "1.27" },
      h2: { fontSize: rem(20), lineHeight: "1.4" },
      h3: { fontSize: rem(16), lineHeight: "1.5" },
      h4: { fontSize: rem(16), lineHeight: "1.5" },
      h5: { fontSize: rem(14), lineHeight: "1.43" },
      h6: { fontSize: rem(13), lineHeight: "1.38" },
    },
  },
  radius: { xs: rem(4), sm: rem(8), md: rem(10), lg: rem(16), xl: rem(999) },
  defaultRadius: "md",
  spacing: { xs: rem(8), sm: rem(12), md: rem(16), lg: rem(24), xl: rem(32) },
  shadows: {
    xs: "0 1px 2px rgba(33, 37, 41, 0.05)",
    sm: "none",
    md: "0 10px 24px rgba(16, 24, 40, 0.14)",
    lg: "0 16px 32px rgba(16, 24, 40, 0.18)",
    xl: "0 24px 48px rgba(16, 24, 40, 0.22)",
  },
  // sm = phones (640 px), lg = the side menu stays open from 1100 px.
  breakpoints: { xs: "36em", sm: "40em", md: "62em", lg: "68.75em", xl: "88em" },
  cursorType: "pointer",
  focusRing: "auto",
  components: {
    Paper: Paper.extend({ defaultProps: { radius: "lg" } }),
    Card: Card.extend({ defaultProps: { radius: "lg", withBorder: true, padding: "lg" } }),
    Button: Button.extend({ defaultProps: { radius: "xl" }, styles: { root: { fontWeight: 700 } } }),
    TextInput: TextInput.extend({ defaultProps: { radius: "xl" } }),
    PasswordInput: PasswordInput.extend({ defaultProps: { radius: "xl" } }),
    NumberInput: NumberInput.extend({ defaultProps: { radius: "xl" } }),
    Select: Select.extend({ defaultProps: { radius: "xl" } }),
    MultiSelect: MultiSelect.extend({ defaultProps: { radius: "xl" } }),
    Autocomplete: Autocomplete.extend({ defaultProps: { radius: "xl" } }),
    Textarea: Textarea.extend({ defaultProps: { radius: "lg" } }),
    ActionIcon: ActionIcon.extend({ defaultProps: { radius: "md" } }),
    Badge: Badge.extend({
      defaultProps: { radius: "xl", variant: "light", size: "md" },
      styles: { root: { textTransform: "none", fontWeight: 600, letterSpacing: 0 } },
    }),
    Table: Table.extend({ defaultProps: { verticalSpacing: "sm", horizontalSpacing: "md" } }),
    Modal: Modal.extend({
      defaultProps: { radius: "lg", shadow: "xl", overlayProps: { backgroundOpacity: 0.4, blur: 2 } },
      styles: { title: { fontWeight: 600, fontSize: rem(18) }, header: { paddingBottom: rem(8) } },
    }),
    Drawer: Drawer.extend({
      defaultProps: { overlayProps: { backgroundOpacity: 0.4, blur: 2 } },
      styles: { title: { fontWeight: 600, fontSize: rem(18) } },
    }),
    Popover: Popover.extend({ defaultProps: { radius: "lg", shadow: "md" } }),
    Menu: Menu.extend({ defaultProps: { radius: "lg", shadow: "md" } }),
    Tooltip: Tooltip.extend({ defaultProps: { radius: "md", withArrow: true, openDelay: 150 } }),
    InputWrapper: InputWrapper.extend({
      styles: {
        label: { fontWeight: 600, fontSize: rem(13), color: C.body, marginBottom: rem(6) },
        description: { fontSize: rem(12), color: C.muted },
      },
    }),
    SegmentedControl: SegmentedControl.extend({ defaultProps: { radius: "md" } }),
    Tabs: Tabs.extend({ styles: { tab: { fontWeight: 600 } } }),
    Alert: Alert.extend({ defaultProps: { radius: "lg" } }),
    Progress: Progress.extend({ defaultProps: { radius: "xl" } }),
    ThemeIcon: ThemeIcon.extend({ defaultProps: { radius: "md" } }),
  },
});

/** Mantine's soft ("light") colours tuned so text on them passes 4.5:1, plus the
 * console's own tokens as CSS variables. */
export const cssVariablesResolver: CSSVariablesResolver = () => {
  const soft: Record<string, [bg: string, hover: string, text: string]> = {
    green: [TONES.good.bg, "#DCF1E0", TONES.good.text],
    teal: ["#E3F5F0", "#D3EEE6", "#0A6650"],
    yellow: [TONES.warn.bg, "#FDEBC4", TONES.warn.text],
    orange: [TONES.serious.bg, "#FDE3D0", TONES.serious.text],
    red: [TONES.crit.bg, "#FADCDC", TONES.crit.text],
    blue: [TONES.info.bg, "#D9E8FB", TONES.info.text],
    indigo: ["#E1F3F0", "#D2EEEA", "#056D6E"],
    violet: [TONES.violet.bg, "#E5DFFF", TONES.violet.text],
    grape: ["#F8EEFC", "#F0DDF8", "#862E9C"],
    cyan: ["#E3F6F9", "#D0EEF3", "#0B6475"],
    gray: [TONES.neutral.bg, "#E9ECF1", TONES.neutral.text],
  };
  const light: Record<string, string> = {
    "--mantine-color-body": C.surface,
    "--mantine-color-text": C.heading,
    "--mantine-color-dimmed": C.muted,
    "--mantine-color-placeholder": "#6B7580",
    "--mantine-color-default-border": C.control,
    "--mantine-color-default-hover": C.subtle,
  };
  for (const [name, [bg, hover, text]] of Object.entries(soft)) {
    light[`--mantine-color-${name}-light`] = bg;
    light[`--mantine-color-${name}-light-hover`] = hover;
    light[`--mantine-color-${name}-light-color`] = text;
    if (["green", "teal", "yellow", "orange", "gray"].includes(name)) light[`--mantine-color-${name}-text`] = text;
  }
  return {
    variables: {
      "--cp-page": C.page,
      "--cp-subtle": C.subtle,
      "--cp-line": C.line,
      "--cp-line-soft": C.lineSoft,
      "--cp-muted": C.muted,
      "--cp-secondary": C.secondary,
      "--cp-body": C.body,
      "--cp-heading": C.heading,
      "--cp-accent": C.accent,
      "--cp-accent-soft": C.accentSoft,
      "--cp-lime": C.lime,
    },
    light,
    dark: {},
  };
};
