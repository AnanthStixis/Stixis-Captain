// Building blocks of the console's look (see the style guide): cards with a header, key
// figures with a trend, status badges that always pair colour with an icon and words,
// meters, quick-view chips, underline tabs and a table pager.
import { Box, Group, Pagination, Paper, Text, TextInput, Title, Tooltip, UnstyledButton, VisuallyHidden, type PaperProps } from "@mantine/core";
import {
  IconAdjustments,
  IconAlertTriangle,
  IconArrowDownRight,
  IconArrowUpRight,
  IconBan,
  IconCircleCheck,
  IconCircleDashed,
  IconCircleMinus,
  IconClock,
  IconEyeOff,
  IconInbox,
  IconInfoCircle,
  IconMinus,
  IconSearch,
  type Icon,
} from "@tabler/icons-react";
import { useCallback, useEffect, useId, type CSSProperties, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { C, TONES, type Tone } from "../theme";

// ------------------------------------------------------------------ cards
/** A white card with an optional header (title, description, actions) and footer. `flush`
 * removes the body padding so a table can run edge to edge. */
export function Section({
  title,
  description,
  actions,
  footer,
  flush,
  children,
  ...rest
}: {
  title?: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  footer?: ReactNode;
  flush?: boolean;
  children?: ReactNode;
} & Omit<PaperProps, "title" | "children">) {
  const id = useId();
  const hasHead = !!(title || actions);
  return (
    <Paper withBorder p={0} component="section" aria-labelledby={title ? id : undefined} className={flush ? "cp-flush" : undefined} {...rest}>
      {hasHead && (
        <Group justify="space-between" align="flex-start" wrap="wrap" gap="sm" px={20} pt={18} pb={flush ? 16 : 0}>
          <Box miw={0} style={{ flex: "1 1 240px" }}>
            {title && (
              <Title order={3} id={id} fz={16} lh="24px">
                {title}
              </Title>
            )}
            {description && (
              <Text size="sm" c="dimmed" mt={2}>
                {description}
              </Text>
            )}
          </Box>
          {actions && (
            <Group gap="xs" wrap="wrap" className="cp-section-actions">
              {actions}
            </Group>
          )}
        </Group>
      )}
      {children != null && (
        <Box
          px={flush ? 0 : 20}
          pt={flush ? 0 : hasHead ? 14 : 18}
          pb={flush ? 0 : 18}
          style={flush && hasHead ? { borderTop: `1px solid ${C.lineSoft}` } : undefined}
        >
          {children}
        </Box>
      )}
      {footer && (
        <Box px={20} py={12} style={{ borderTop: `1px solid ${C.lineSoft}` }}>
          {footer}
        </Box>
      )}
    </Paper>
  );
}

/** A small rounded square holding an icon (key figures, list items). */
export function IconTile({ icon: I, tone, size = 32, bg }: { icon: Icon; tone?: Tone; size?: number; bg?: string }) {
  const t = tone ? TONES[tone] : null;
  return (
    <Box
      aria-hidden
      style={{
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        flex: "none",
        width: size,
        height: size,
        borderRadius: "50%",
        background: bg ?? (t ? t.bg : C.page),
        color: t ? t.text : C.secondary,
      }}
    >
      <I size={Math.round(size * 0.56)} stroke={1.8} />
    </Box>
  );
}

// ------------------------------------------------------------ key figures
/** A tiny trend line: grey, with the latest step and point in the accent colour. */
export function Sparkline({ values, label, width = 112, height = 40 }: { values: number[]; label: string; width?: number; height?: number }) {
  if (values.length < 2) return null;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const span = hi - lo || 1;
  const pts = values.map((v, i) => [
    Math.round((2 + (i * (width - 6)) / (values.length - 1)) * 10) / 10,
    Math.round((height - 3 - ((v - lo) / span) * (height - 8)) * 10) / 10,
  ]);
  const s = (p: number[]) => `${p[0]},${p[1]}`;
  const last = pts[pts.length - 1]!;
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label={label} style={{ flex: "none", overflow: "visible" }}>
      <polyline points={pts.map(s).join(" ")} fill="none" stroke="#fff" strokeOpacity={0.9} strokeWidth={4.5} strokeLinecap="round" strokeLinejoin="round" />
      <polyline points={pts.map(s).join(" ")} fill="none" stroke={C.spark} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" />
      <polyline points={`${s(pts[pts.length - 2]!)} ${s(last)}`} fill="none" stroke={C.accent} strokeWidth={2} strokeLinecap="round" />
      <circle cx={last[0]} cy={last[1]} r={3.5} fill={C.accent} stroke="#fff" strokeWidth={2} />
    </svg>
  );
}

/** Change against the previous period. `good` colours it: true green, false red, null grey. */
export function Delta({ pct, good }: { pct: number | null; good: boolean | null }) {
  if (pct == null) return null;
  const flat = Math.abs(pct) < 0.05;
  const I = flat ? IconMinus : pct > 0 ? IconArrowUpRight : IconArrowDownRight;
  const t = flat || good == null || !Number.isFinite(pct) ? TONES.neutral : good ? TONES.good : TONES.crit;
  const text = flat
    ? "No change"
    : !Number.isFinite(pct)
      ? "New"
      : `${Math.abs(pct) >= 10 ? Math.round(Math.abs(pct)).toLocaleString() : Math.abs(pct).toFixed(1)}%`;
  return (
    <span
      className="tnum"
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 3,
        height: 22,
        padding: "0 6px",
        borderRadius: 6,
        fontSize: 12,
        fontWeight: 600,
        background: t.bg,
        color: t.text,
        whiteSpace: "nowrap",
      }}
    >
      <I size={14} stroke={2} aria-hidden />
      <span>
        {!flat && <VisuallyHidden>{pct > 0 ? "Up " : "Down "}</VisuallyHidden>}
        {text}
      </span>
    </span>
  );
}

/** Percent change from `before` to `now`; null when there is nothing to compare with,
 * Infinity when there was none before ("New"). */
export function change(now: number, before: number | null | undefined): number | null {
  if (before == null || before < 0) return null;
  if (before === 0) return now === 0 ? 0 : Infinity;
  return ((now - before) / before) * 100;
}

/** A key figure: label and icon, the number with its trend line, and the change. */
export function KpiCard({
  label,
  value,
  icon,
  spark,
  sparkLabel,
  delta,
  note,
  valueColor,
  tone,
  to,
}: {
  label: string;
  value: ReactNode;
  icon?: Icon;
  spark?: number[];
  sparkLabel?: string;
  delta?: ReactNode;
  note?: ReactNode;
  valueColor?: string;
  /** Tints the icon circle. */
  tone?: Tone;
  /** The page with the detail behind this figure: the whole card opens it. */
  to?: string;
}) {
  const card = (
    <Paper withBorder p={20} className={`cp-kpi cp-tile ${to ? "cp-tile-linked" : "cp-tile-direct"}`} style={{ display: "flex", flexDirection: "column", gap: 10, minWidth: 0 }}>
      <Group justify="space-between" wrap="nowrap" gap="xs">
        <Text c={C.secondary} lineClamp={2}>
          {label}
        </Text>
        {icon && <IconTile icon={icon} tone={tone} bg="#fff" size={44} />}
      </Group>
      <Group justify="space-between" align="flex-end" wrap="wrap" gap="xs">
        <Text className="tnum" fz={30} lh="38px" fw={700} c={valueColor ?? C.heading} style={{ whiteSpace: "nowrap" }}>
          {value}
        </Text>
        {spark && spark.length > 1 && <Sparkline values={spark} label={sparkLabel ?? `${label} trend`} />}
      </Group>
      {(delta || note) && (
        <Group gap={8} wrap="wrap" fz={13} lh="18px">
          {delta}
          {note && <Text span fz={13} c={C.secondary}>{note}</Text>}
        </Group>
      )}
    </Paper>
  );
  if (!to) return card;
  return (
    <Link to={to} className="cp-kpi-link" aria-label={`${label}: see details`}>
      {card}
    </Link>
  );
}

// ---------------------------------------------------------------- status
/** A result or state: colour, icon and words together. */
export function StatusBadge({ tone, icon: I, children, size = "md" }: { tone: Tone; icon?: Icon | null; children: ReactNode; size?: "sm" | "md" }) {
  const t = TONES[tone];
  const sm = size === "sm";
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 6,
        height: sm ? 22 : 24,
        padding: I ? (sm ? "0 8px 0 6px" : "0 10px 0 8px") : sm ? "0 8px" : "0 10px",
        borderRadius: 999,
        fontSize: 12,
        lineHeight: "16px",
        fontWeight: 600,
        whiteSpace: "nowrap",
        background: t.bg,
        color: t.text,
        maxWidth: "100%",
      }}
    >
      {I && <I size={14} stroke={2} aria-hidden style={{ flex: "none" }} />}
      <span style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{children}</span>
    </span>
  );
}

/** Backend outcome colours (Mantine colour names) as a tone with its icon. */
export const TONE_OF: Record<string, [Tone, Icon]> = {
  green: ["good", IconCircleCheck],
  teal: ["info", IconEyeOff],
  blue: ["info", IconInfoCircle],
  indigo: ["info", IconInfoCircle],
  yellow: ["warn", IconClock],
  orange: ["serious", IconAlertTriangle],
  red: ["crit", IconBan],
  violet: ["violet", IconAdjustments],
  grape: ["violet", IconAdjustments],
  gray: ["neutral", IconCircleDashed],
};

export function toneOf(color: string | null | undefined): [Tone, Icon] {
  return TONE_OF[color ?? "gray"] ?? TONE_OF.gray!;
}

/** What Captain decided, in plain words. */
export const DECISIONS: Record<string, { label: string; tone: Tone; icon: Icon }> = {
  ALLOW: { label: "Allowed", tone: "good", icon: IconCircleCheck },
  ALLOW_WITH_REDACTION: { label: "Allowed, data hidden", tone: "info", icon: IconEyeOff },
  ALLOW_WITH_LIMITS: { label: "Allowed with limits", tone: "neutral", icon: IconCircleMinus },
  REQUIRE_APPROVAL: { label: "Waiting for approval", tone: "warn", icon: IconClock },
  BLOCK: { label: "Blocked", tone: "crit", icon: IconBan },
  OBSERVE_ONLY: { label: "Recorded only", tone: "neutral", icon: IconCircleDashed },
};

// ----------------------------------------------------------------- meters
/** How much of a limit is used: indigo, amber from `warnAt`, red from 100%. */
export function Meter({
  value,
  label,
  warnAt = 80,
  plain,
  progress,
  height = 6,
  width,
  marker,
}: {
  value: number;
  label: string;
  warnAt?: number;
  /** A share rather than a limit: always grey-blue, never amber or red. */
  plain?: boolean;
  /** Progress towards a goal: indigo, green when complete. */
  progress?: boolean;
  height?: number;
  width?: number | string;
  /** Optional tick, e.g. where spending should be by today (0–100). */
  marker?: number | null;
}) {
  const tone: Tone = plain ? "neutral" : progress ? (value >= 100 ? "good" : "info") : value >= 100 ? "crit" : value >= warnAt ? "warn" : "info";
  const t = TONES[tone];
  // The normal state is the brand green; amber, red and "complete" keep their meaning.
  const fill = plain ? "#7A869A" : tone === "info" ? C.chart : t.fill;
  const track = plain ? C.lineSoft : tone === "info" ? C.accentSoft : t.track;
  const w = Math.max(0, Math.min(100, value));
  return (
    <Box
      role="meter"
      aria-label={label}
      aria-valuenow={Math.round(value)}
      aria-valuemin={0}
      aria-valuemax={100}
      style={{ position: "relative", width: width ?? "100%", height, borderRadius: 999, background: track, flex: width ? "none" : undefined }}
    >
      <Box style={{ width: `${w}%`, minWidth: value > 0 ? 2 : 0, height: "100%", borderRadius: 999, background: fill }} />
      {marker != null && marker > 0 && marker < 100 && (
        <Box aria-hidden style={{ position: "absolute", left: `${marker}%`, top: -3, bottom: -3, width: 2, borderRadius: 1, background: C.heading }} />
      )}
    </Box>
  );
}

/** Text colour that goes with Meter's tone. */
export function meterTextColor(value: number, warnAt = 80): string {
  return value >= 100 ? TONES.crit.text : value >= warnAt ? TONES.warn.text : C.heading;
}

/** A horizontal bar for ranked lists ("Why calls were stopped"). */
export function RankBar({ label, value, max, display }: { label: ReactNode; value: number; max: number; display?: ReactNode }) {
  return (
    <Box>
      <Group justify="space-between" gap="sm" wrap="nowrap" mb={6}>
        <Text size="sm" c={C.body} truncate>
          {label}
        </Text>
        <Text size="sm" fw={600} className="tnum">
          {display ?? value.toLocaleString()}
        </Text>
      </Group>
      <Box aria-hidden style={{ height: 8, borderRadius: 999, background: C.lineSoft }}>
        <Box style={{ width: `${max && value > 0 ? Math.max(2, Math.min(100, (value / max) * 100)) : 0}%`, height: "100%", borderRadius: 999, background: C.chart }} />
      </Box>
    </Box>
  );
}

// ------------------------------------------------------------ navigation
/** Pressable chips with counts that switch a list's view (All, Blocked, ...). */
export function QuickViews<T extends string>({
  value,
  onChange,
  items,
  label,
}: {
  value: T;
  onChange: (v: T) => void;
  items: { value: T; label: string; count?: number | null }[];
  label: string;
}) {
  return (
    <Group gap={8} wrap="nowrap" role="group" aria-label={label} style={{ overflowX: "auto", scrollbarWidth: "none", paddingBottom: 2 }}>
      {items.map((i) => {
        const on = i.value === value;
        return (
          <UnstyledButton
            key={i.value}
            aria-pressed={on}
            onClick={() => onChange(i.value)}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 8,
              flex: "none",
              height: 32,
              padding: "0 12px",
              borderRadius: 999,
              border: `1px solid ${on ? C.accent : C.line}`,
              background: on ? C.accentSoft : "#fff",
              color: on ? C.accentHover : C.body,
              fontSize: 13,
              fontWeight: 600,
              whiteSpace: "nowrap",
            }}
          >
            {i.label}
            {i.count != null && (
              <span className="tnum" style={{ fontWeight: 500, color: on ? C.accentHover : C.muted }}>
                {i.count.toLocaleString()}
              </span>
            )}
          </UnstyledButton>
        );
      })}
    </Group>
  );
}

/** Underline tabs with counts. */
export function LineTabs<T extends string>({
  value,
  onChange,
  items,
  label,
  style,
}: {
  value: T;
  onChange: (v: T) => void;
  items: { value: T; label: string; count?: number | null }[];
  label: string;
  style?: CSSProperties;
}) {
  return (
    <Box
      role="tablist"
      aria-label={label}
      style={{ display: "flex", gap: 20, overflowX: "auto", overflowY: "hidden", scrollbarWidth: "none", boxShadow: `inset 0 -1px 0 ${C.line}`, ...style }}
    >
      {items.map((i) => {
        const on = i.value === value;
        return (
          <UnstyledButton
            key={i.value}
            role="tab"
            aria-selected={on}
            onClick={() => onChange(i.value)}
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 8,
              flex: "none",
              height: 40,
              padding: "0 2px",
              borderBottom: `2px solid ${on ? C.accent : "transparent"}`,
              color: on ? C.accentHover : C.secondary,
              fontSize: 14,
              fontWeight: 600,
              whiteSpace: "nowrap",
            }}
          >
            {i.label}
            {i.count != null && (
              <span
                className="tnum"
                style={{
                  minWidth: 22,
                  height: 20,
                  padding: "0 7px",
                  borderRadius: 10,
                  background: on ? C.accentSoft : "#F2F4F7",
                  color: on ? C.accentHover : C.secondary,
                  fontSize: 12,
                  lineHeight: "20px",
                  textAlign: "center",
                }}
              >
                {i.count}
              </span>
            )}
          </UnstyledButton>
        );
      })}
    </Box>
  );
}

/** "1–25 of 137" with page buttons. */
export function Pager({ page, pageSize, total, onChange }: { page: number; pageSize: number; total: number; onChange: (p: number) => void }) {
  if (total === 0) return null;
  const from = (page - 1) * pageSize + 1;
  const to = Math.min(total, page * pageSize);
  return (
    <Group justify="space-between" wrap="wrap" gap="sm">
      <Text size="sm" c="dimmed" className="tnum">
        {from.toLocaleString()}–{to.toLocaleString()} of {total.toLocaleString()}
      </Text>
      {total > pageSize && <Pagination size="sm" value={page} onChange={onChange} total={Math.ceil(total / pageSize)} siblings={1} boundaries={1} />}
    </Group>
  );
}

// ----------------------------------------------------------------- search
/** A list's search text, kept in the address (?q=) so a link (or the Ctrl K search) can
 * open the list already filtered. */
export function useUrlSearch(): [string, (v: string) => void] {
  const [params, setParams] = useSearchParams();
  const set = useCallback(
    (v: string) =>
      setParams(
        (p) => {
          const n = new URLSearchParams(p);
          if (v) n.set("q", v);
          else n.delete("q");
          return n;
        },
        { replace: true },
      ),
    [setParams],
  );
  return [params.get("q") ?? "", set];
}

/** Opens a page's "add" form when the address asks for it with ?new=1 (the Ctrl K search
 * does this), then takes the flag out of the address so a reload or Back does not open the
 * form again. `allowed` is undefined while that is not known yet; the form then waits. */
export function useNewFromAddress(open: () => void, allowed: boolean | undefined) {
  const [params, setParams] = useSearchParams();
  const asked = params.get("new") === "1";
  useEffect(() => {
    if (!asked || allowed === undefined) return;
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        n.delete("new");
        return n;
      },
      { replace: true },
    );
    if (allowed) open();
    // Runs when the flag or the permission changes, not on every new `open` function.
  }, [asked, allowed]);
}

/** The search field at the top of a list. On a phone it takes the card's full width
 * (styles.css). */
export function SearchBox({ value, onChange, label, placeholder }: { value: string; onChange: (v: string) => void; label: string; placeholder: string }) {
  return (
    <TextInput
      className="cp-search"
      type="search"
      aria-label={label}
      placeholder={placeholder}
      leftSection={<IconSearch size={16} />}
      value={value}
      onChange={(e) => onChange(e.currentTarget.value)}
      w={{ base: "100%", xs: 280 }}
    />
  );
}

/** Does any of these texts contain the search? An empty search matches everything. */
export function matches(search: string, ...texts: (string | null | undefined)[]): boolean {
  const n = search.trim().toLowerCase();
  return !n || texts.some((t) => !!t && t.toLowerCase().includes(n));
}

// ------------------------------------------------------------------ people
export function initials(name: string): string {
  const clean = name.replace(/^app:/, "").replace(/@.*/, "").replace(/[._-]+/g, " ").trim();
  const parts = clean.split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0]!.slice(0, 2).toUpperCase();
  return (parts[0]![0]! + parts[parts.length - 1]![0]!).toUpperCase();
}

/** Round initials for a person, or a square for an app. */
export function Who({ name, sub, app }: { name: string; sub?: ReactNode; app?: boolean }) {
  return (
    <Group gap={10} wrap="nowrap" miw={0}>
      <Box
        aria-hidden
        style={{
          display: "inline-flex",
          alignItems: "center",
          justifyContent: "center",
          flex: "none",
          width: 28,
          height: 28,
          borderRadius: app ? 7 : "50%",
          background: app ? "#F2F4F7" : C.accentSoft,
          color: app ? C.secondary : C.accentHover,
          fontSize: 11,
          fontWeight: 600,
        }}
      >
        {initials(name)}
      </Box>
      <Box miw={0}>
        <Text size="sm" fw={500} c={C.heading} truncate title={name}>
          {name}
        </Text>
        {sub && (
          <Text fz={12} c="dimmed" truncate>
            {sub}
          </Text>
        )}
      </Box>
    </Group>
  );
}

/** A code-like identifier (AI system id, key id) in a quiet chip. */
export function Code({ children }: { children: ReactNode }) {
  return (
    <span
      className="mono"
      style={{ display: "inline-block", padding: "1px 6px", borderRadius: 6, background: "#F2F4F7", color: C.body, whiteSpace: "nowrap" }}
    >
      {children}
    </span>
  );
}

// ------------------------------------------------------------------ empty
export function EmptyState({ title, children, icon: I = IconInbox, action }: { title: string; children?: ReactNode; icon?: Icon; action?: ReactNode }) {
  return (
    <Box py={36} px="md" ta="center">
      <Box
        aria-hidden
        mx="auto"
        mb={12}
        style={{ display: "flex", alignItems: "center", justifyContent: "center", width: 44, height: 44, borderRadius: 12, background: C.page, color: C.secondary }}
      >
        <I size={22} stroke={1.8} />
      </Box>
      <Text fw={600} c={C.heading}>
        {title}
      </Text>
      {children && (
        <Text size="sm" c="dimmed" mt={4} maw={460} mx="auto">
          {children}
        </Text>
      )}
      {action && <Box mt="md">{action}</Box>}
    </Box>
  );
}

/** A label with a tooltip that explains it. */
export function Hint({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Tooltip label={label} multiline maw={280}>
      <span style={{ textDecoration: "underline dotted", textUnderlineOffset: 3, cursor: "help" }}>{children}</span>
    </Tooltip>
  );
}
