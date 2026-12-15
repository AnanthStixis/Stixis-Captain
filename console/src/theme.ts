// The console's look: one light theme, a deep green brand with a lime highlight, Manrope
// headings over IBM Plex Sans, rounded cards and a 4 px spacing grid.
// Values come from the approved style guide; pages keep Mantine components and only
// their styling changes here.
import {
  ActionIcon,
  Alert,
  Badge,
  Button,
  Card,
  createTheme,
  Drawer,
  InputWrapper,
  Menu,
  Modal,
  Paper,
  Popover,
  Progress,
  rem,
  SegmentedControl,
  Table,
  Tabs,
  ThemeIcon,
  Tooltip,
  type CSSVariablesResolver,
  type MantineColorsTuple,
} from "@mantine/core";

/** Neutrals with a slight green bias. 1 is the page, 3 card borders, 4 input borders,
 * 6 muted text (passes 4.5:1 on white and on the page), 8 body text. */
const gray: MantineColorsTuple = [
  "#F8FAF9",
  "#F2F5F3",
  "#EAF0EC",
  "#E2E9E5",
  "#CFD8D3",
  "#93A39B",
  "#5B6C64",
  "#4A5B53",
  "#3F5149",
  "#1C2E27",
];

/** The brand: a deep green. Mantine's "indigo" is replaced by it, so every primary button,
 * link, focus ring and chart colour follows. 8 is the main colour. */
const brand: MantineColorsTuple = [
  "#F1F8F5",
  "#E3F2EC",
  "#C9E6DA",
  "#A3D2C0",
  "#6DB39A",
  "#3F917A",
  "#2A7A65",
  "#1F6858",
  "#1B5E4F",
  "#134539",
];

/** Design tokens used by the console's own components (also available as CSS variables). */
export const C = {
  page: "#F2F5F3",
  surface: "#FFFFFF",
  subtle: "#F8FAF9",
  line: "#E2E9E5",
  lineSoft: "#EAF0EC",
  control: "#CFD8D3",
  muted: "#5B6C64",
  secondary: "#4A5B53",
  body: "#3F5149",
  heading: "#10261F",
  accent: "#1B5E4F",
  accentHover: "#134539",
  accentSoft: "#E3F2EC",
  accentTrack: "#C9E6DA",
  lime: "#C8F56A",
  chart: "#3F917A",
  chartHover: "#1B5E4F",
  spark: "#93A39B",
  other: "#93A39B",
} as const;

/** Status tones: text on a soft background, plus a stronger fill for meters and marks.
 * A status colour is always shown with an icon and words, never on its own. */
export const TONES = {
  good: { text: "#006C10", bg: "#E9F7EC", fill: "#0AAC23", track: "#D7F0DC" },
  info: { text: "#1D4F91", bg: "#E8F1FD", fill: "#2F6FDB", track: "#D9E8FB" },
  warn: { text: "#8A5A00", bg: "#FFF4DB", fill: "#FBB315", track: "#FFF4DB" },
  serious: { text: "#9C3B00", bg: "#FFEFE3", fill: "#F47230", track: "#FFE3CF" },
  crit: { text: "#B42318", bg: "#FDECEC", fill: "#DC3C3D", track: "#FDECEC" },
  neutral: { text: "#3F5149", bg: "#EEF2F0", fill: "#93A39B", track: "#EAF0EC" },
  violet: { text: "#5B3CC4", bg: "#F1EEFF", fill: "#6A4CE2", track: "#E5DFFF" },
} as const;
export type Tone = keyof typeof TONES;

/** Chart colours, always used in this order (checked for colour-blind readers). Charts of
 * parts of a whole use the first four and group the rest as "Other" in C.other. */
export const SERIES = ["#257DE0", "#F47230", "#00B894", "#F2A600", "#EE7FAC", "#008A17", "#6A4CE2", "#EC4647"];

export const theme = createTheme({
  primaryColor: "indigo",
  primaryShade: { light: 8, dark: 6 },
  colors: { gray, indigo: brand },
  black: C.heading,
  white: C.surface,
  fontFamily: '"IBM Plex Sans", system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
  fontFamilyMonospace: 'ui-monospace, SFMono-Regular, Menlo, Consolas, "Liberation Mono", monospace',
  fontSizes: { xs: rem(12), sm: rem(14), md: rem(14), lg: rem(16), xl: rem(18) },
  lineHeights: { xs: "1.34", sm: "1.43", md: "1.43", lg: "1.5", xl: "1.56" },
  headings: {
    fontFamily: '"Manrope Variable", "IBM Plex Sans", system-ui, sans-serif',
    fontWeight: "700",
    sizes: {
      h1: { fontSize: rem(30), lineHeight: "1.27" },
      h2: { fontSize: rem(24), lineHeight: "1.33" },
      h3: { fontSize: rem(18), lineHeight: "1.56" },
      h4: { fontSize: rem(16), lineHeight: "1.5" },
      h5: { fontSize: rem(14), lineHeight: "1.43" },
      h6: { fontSize: rem(13), lineHeight: "1.38" },
    },
  },
  radius: { xs: rem(4), sm: rem(8), md: rem(10), lg: rem(16), xl: rem(20) },
  defaultRadius: "md",
  spacing: { xs: rem(8), sm: rem(12), md: rem(16), lg: rem(24), xl: rem(32) },
  shadows: {
    xs: "0 1px 2px rgba(16, 38, 31, 0.05)",
    sm: "0 2px 12px rgba(16, 38, 31, 0.08)",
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
    Button: Button.extend({ styles: { root: { fontWeight: 600 } } }),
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
    indigo: ["#E3F2EC", "#D3EBE1", "#1B5E4F"],
    violet: [TONES.violet.bg, "#E5DFFF", TONES.violet.text],
    grape: ["#F8EEFC", "#F0DDF8", "#862E9C"],
    cyan: ["#E3F6F9", "#D0EEF3", "#0B6475"],
    gray: [TONES.neutral.bg, "#E9ECF1", TONES.neutral.text],
  };
  const light: Record<string, string> = {
    "--mantine-color-body": C.surface,
    "--mantine-color-text": C.heading,
    "--mantine-color-dimmed": C.muted,
    "--mantine-color-placeholder": "#6B7C74",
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
