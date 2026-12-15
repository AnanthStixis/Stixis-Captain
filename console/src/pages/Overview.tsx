import { BarChart } from "@mantine/charts";
import { Box, Button, Grid, Group, Menu, SegmentedControl, SimpleGrid, Stack, Text, Tooltip, UnstyledButton } from "@mantine/core";
import {
  IconActivity,
  IconAlertTriangle,
  IconArrowRight,
  IconBan,
  IconCalendar,
  IconCash,
  IconChecklist,
  IconChevronDown,
  IconCoin,
  IconShieldCheck,
  IconDownload,
  IconEyeOff,
  IconKey,
  IconPower,
  type Icon,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, download, type Consumption, type ConsumptionRow, type EventItem, type KeyView, type Overview, type UsageBreakdown, type UserView } from "../api";
import { can, useMe } from "../App";
import { notifyError, PageHeader, QueryState } from "../components/common";
import { change, Delta, EmptyState, IconTile, KpiCard, Meter, meterTextColor, RankBar, Section, StatusBadge, toneOf } from "../components/ui";
import { ago, money, moneyShort, pctText, TOOL_LABEL } from "../format";
import { C, SERIES, type Tone } from "../theme";

const PERIODS = [
  { value: "1", label: "Last 24 hours" },
  { value: "7", label: "Last 7 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
];

/** Why a call was stopped, in a few words (the full sentence is in Activity). */
export const REASON_SHORT: Record<string, string> = {
  MODEL_NOT_ALLOWED: "Model not approved",
  TOOL_NOT_ALLOWED: "Tool not allowed",
  ATTRIBUTE_RULE_BLOCKED: "Attribute rule",
  BUDGET_EXHAUSTED: "Over a budget limit",
  BUDGET_NOT_CONFIGURED: "No budget set",
  SECRET_DETECTED: "Password or secret",
  KEY_REVOKED: "Key revoked or expired",
  AUTH_INVALID: "Key missing or wrong",
  KILL_SWITCH_ACTIVE: "Kill switch on",
  RATE_LIMITED: "Too many requests",
  INJECTION_DETECTED: "Prompt injection",
  CONTEXT_UNRESOLVED: "Unknown AI system",
  TOOL_NOT_REGISTERED: "Tool not registered",
  MODEL_NOT_REGISTERED: "Model not registered",
  MODEL_NOT_PRICED: "Model has no price",
  NO_ROUTE: "No provider set up",
  PROVIDER_ERROR: "Provider error",
  OUTPUT_BLOCKED: "Answer blocked",
  APPROVAL_REQUIRED: "Needs approval",
  CONTENT_TOO_LARGE: "Request too large",
  CONTROL_UNAVAILABLE: "Safety check unavailable",
  TOOL_ARGUMENTS_INVALID: "Tool input not valid",
  PII_REDACTED: "Personal data hidden",
  SECRET_REDACTED: "Secret hidden",
  PERSONAL_USE_DETECTED: "Personal use",
  PURPOSE_PERSONAL_USE: "Personal use",
  NOT_WORK_RELATED_BLOCKED: "Not work related",
  // A retired rule: only old evidence carries it. Kept apart from "Not work related", which is a different rule.
  NON_TECHNICAL_BLOCKED: "Not technical (retired rule)",
};

export function reasonShort(code: string): string {
  if (REASON_SHORT[code]) return REASON_SHORT[code]!;
  const s = code.replaceAll("_", " ").toLowerCase();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

type Day = { day: string; calls: number; ai_calls: number; refused: number; spend_micros: number };

/** One entry per UTC day of the period, with zeros for days without activity. */
function fillDays(daily: Day[], days: number): Day[] {
  const by = new Map(daily.map((d) => [d.day, d]));
  const out: Day[] = [];
  const now = new Date();
  const start = new Date(now.getTime() - days * 86_400_000);
  const d = new Date(Date.UTC(start.getUTCFullYear(), start.getUTCMonth(), start.getUTCDate()));
  const end = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  while (d.getTime() <= end) {
    const key = d.toISOString().slice(0, 10);
    out.push(by.get(key) ?? { day: key, calls: 0, ai_calls: 0, refused: 0, spend_micros: 0 });
    d.setUTCDate(d.getUTCDate() + 1);
  }
  return out;
}

const dayLabel = (key: string) => new Date(`${key}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short", timeZone: "UTC" });
const sum = (r: Record<string, number>) => Object.values(r).reduce((a, b) => a + b, 0);

/** Where spending should be by now, as a percent of the budget period (0–100). */
function pace(c: Consumption): number {
  const since = new Date(c.since).getTime();
  const now = Date.now();
  if (c.period === "DAILY") return Math.min(100, ((now - since) / 86_400_000) * 100);
  const s = new Date(c.since);
  const end = Date.UTC(s.getUTCFullYear(), s.getUTCMonth() + 1, 1);
  return Math.min(100, Math.max(0, ((now - since) / (end - since)) * 100));
}

export function OverviewPage() {
  const me = useMe().data;
  const [days, setDays] = useState("30");
  const n = Number(days);
  const q = useQuery({ queryKey: ["overview", days], queryFn: () => api.get<Overview>(`/overview?days=${days}`) });
  // The same report over twice the period: the difference is the previous period.
  const prev = useQuery({ queryKey: ["overview", String(n * 2)], queryFn: () => api.get<Overview>(`/overview?days=${n * 2}`) });
  const o = q.data;
  const p = prev.data;
  const period = PERIODS.find((x) => x.value === days)!;
  const range = `${new Date(Date.now() - n * 86_400_000).toLocaleDateString(undefined, { day: "numeric", month: "short" })} – ${new Date().toLocaleDateString(undefined, { day: "numeric", month: "short" })}`;

  return (
    <>
      <PageHeader
        title="Overview"
        description="How AI is used across the company: spend, calls, what Captain stopped, and what needs you."
        actions={
          <>
            <Menu position="bottom-end" width={220}>
              <Menu.Target>
                <Button variant="default" leftSection={<IconCalendar size={16} />} rightSection={<IconChevronDown size={14} />}>
                  {period.label}
                  <Text span c="dimmed" fw={500} ml={8} visibleFrom="sm">
                    {range}
                  </Text>
                </Button>
              </Menu.Target>
              <Menu.Dropdown>
                {PERIODS.map((x) => (
                  <Menu.Item key={x.value} onClick={() => setDays(x.value)} fw={x.value === days ? 600 : undefined}>
                    {x.label}
                  </Menu.Item>
                ))}
              </Menu.Dropdown>
            </Menu>
            {can(me, "usage:read") && (
              <Button
                leftSection={<IconDownload size={16} />}
                onClick={() => {
                  const t = new Date();
                  download(`/reports/monthly?year=${t.getFullYear()}&month=${t.getMonth() + 1}&format=xlsx`, "captain-report.xlsx").catch(notifyError);
                }}
              >
                Download report
              </Button>
            )}
          </>
        }
      />
      <QueryState isLoading={q.isLoading} error={q.error}>
        {o && (
          <Stack gap="lg">
            <Hero o={o} label={period.label.toLowerCase()} />
            <Kpis o={o} p={p} days={n} />
            <Grid gutter={20}>
              <Grid.Col span={{ base: 12, xl: can(me, "budget:read") ? 8 : 12 }}>
                <SpendChart o={o} days={n} />
              </Grid.Col>
              {can(me, "budget:read") && (
                <Grid.Col span={{ base: 12, xl: 4 }}>
                  <BudgetCard />
                </Grid.Col>
              )}
            </Grid>
            <Box style={{ display: "grid", gap: 20, gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 340px), 1fr))" }}>
              <StoppedCard o={o} />
              <TeamSpend days={days} />
              <Attention o={o} />
            </Box>
            <RecentActivity />
            <Text fz={12} c="dimmed">
              Governed: {o.definitions.governed} Observed: {o.definitions.observed} Estimated spend: {o.definitions.estimated_spend}
            </Text>
          </Stack>
        )}
      </QueryState>
    </>
  );
}

// ---------------------------------------------------------------- top band
/** What Captain did in the period, in one line; only figures from the report. */
function Hero({ o, label }: { o: Overview; label: string }) {
  const refused = sum(o.refusals_by_reason);
  const hidden = o.decisions.ALLOW_WITH_REDACTION ?? 0;
  return (
    <section className="cp-hero" aria-label="Summary">
      <span className="cp-hero-mark" aria-hidden>
        <IconShieldCheck size={30} stroke={1.9} />
      </span>
      <Box miw={0} style={{ flex: "1 1 280px" }}>
        <h2>{o.governed_calls === 0 ? "Captain is ready to check every request" : "Captain checked every request"}</h2>
        <Text fz={14} mt={4} c={C.body}>
          {o.governed_calls === 0
            ? `No AI calls in the ${label}. Connect a tool to start.`
            : `${o.governed_calls.toLocaleString()} AI calls in the ${label}: ${refused.toLocaleString()} stopped and ${hidden.toLocaleString()} with personal data hidden.`}
        </Text>
      </Box>
      <Group gap={8} wrap="wrap">
        <span className="cp-hero-chip">{refused.toLocaleString()} stopped</span>
        <span className="cp-hero-chip">{hidden.toLocaleString()} data hidden</span>
        <Button component={Link} to="/activity" rightSection={<IconArrowRight size={16} />}>
          See the activity
        </Button>
      </Group>
    </section>
  );
}

// ------------------------------------------------------------ key figures
function Kpis({ o, p, days }: { o: Overview; p: Overview | undefined; days: number }) {
  const filled = useMemo(() => fillDays(o.daily, days), [o.daily, days]);
  const refused = sum(o.refusals_by_reason);
  const hidden = o.decisions.ALLOW_WITH_REDACTION ?? 0;
  const before = p && {
    spend: p.spend_micros - o.spend_micros,
    calls: p.governed_calls - o.governed_calls,
    refused: sum(p.refusals_by_reason) - refused,
    hidden: (p.decisions.ALLOW_WITH_REDACTION ?? 0) - hidden,
  };
  const vs = `vs previous ${days === 1 ? "24 hours" : `${days} days`}`;
  return (
    <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
      <KpiCard
        to={`/usage?days=${days}`}
        label="AI spend"
        icon={IconCoin}
        tone="info"
        value={moneyShort(o.spend_micros)}
        spark={filled.map((d) => d.spend_micros)}
        sparkLabel="Spend per day"
        delta={<Delta pct={change(o.spend_micros, before?.spend)} good={null} />}
        note={o.estimated_spend_micros ? `${vs} · incl. ${money(o.estimated_spend_micros)} estimated` : vs}
      />
      <KpiCard
        to={`/activity?days=${days}`}
        label="Governed calls"
        icon={IconActivity}
        tone="good"
        value={o.governed_calls.toLocaleString()}
        spark={filled.map((d) => d.calls)}
        sparkLabel="Governed calls per day"
        delta={<Delta pct={change(o.governed_calls, before?.calls)} good={before ? o.governed_calls >= before.calls : null} />}
        note={vs}
      />
      <KpiCard
        to={`/activity?days=${days}&decision=BLOCK`}
        label="Stopped by Captain"
        icon={IconBan}
        tone="crit"
        value={refused.toLocaleString()}
        spark={filled.map((d) => d.refused)}
        sparkLabel="Calls stopped per day"
        delta={<Delta pct={change(refused, before?.refused)} good={before ? refused <= before.refused : null} />}
        note={vs}
      />
      <KpiCard
        to={`/activity?days=${days}&decision=ALLOW_WITH_REDACTION`}
        label="Messages with data hidden"
        icon={IconEyeOff}
        tone="warn"
        value={hidden.toLocaleString()}
        delta={<Delta pct={change(hidden, before?.hidden)} good={null} />}
        note={vs}
      />
    </SimpleGrid>
  );
}

// -------------------------------------------------------------- the chart
function SpendChart({ o, days }: { o: Overview; days: number }) {
  const [show, setShow] = useState<"spend" | "calls">("spend");
  const filled = useMemo(() => fillDays(o.daily, days), [o.daily, days]);
  const data = filled.map((d) => ({ day: dayLabel(d.day), spend: d.spend_micros / 1_000_000, calls: d.ai_calls }));
  const total = show === "spend" ? o.spend_micros / 1_000_000 : filled.reduce((a, d) => a + d.ai_calls, 0);
  const avg = data.length ? total / data.length : 0;
  const fmt = (v: number) => (show === "spend" ? (v < 1 && v > 0 ? `$${v.toFixed(4)}` : `$${v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`) : Math.round(v).toLocaleString());
  const empty = filled.every((d) => (show === "spend" ? d.spend_micros === 0 : d.ai_calls === 0));
  return (
    <Section
      title={show === "spend" ? "Spend per day" : "AI calls per day"}
      description={
        <>
          Total <b className="tnum">{fmt(total)}</b> · average <b className="tnum">{fmt(avg)}</b> a day
        </>
      }
      actions={
        <SegmentedControl
          size="xs"
          value={show}
          onChange={(v) => setShow(v as "spend" | "calls")}
          data={[
            { value: "spend", label: "Spend" },
            { value: "calls", label: "AI calls" },
          ]}
          aria-label="Show"
        />
      }
      h="100%"
    >
      {empty ? (
        <EmptyState title={show === "spend" ? "Nothing spent in this period" : "No AI calls in this period"} icon={IconActivity} />
      ) : (
        <BarChart
          h={260}
          data={data}
          dataKey="day"
          series={[{ name: show, color: "indigo.8", label: show === "spend" ? "Spend" : "AI calls" }]}
          valueFormatter={fmt}
          gridAxis="y"
          tickLine="none"
          strokeDasharray="0"
          barProps={{ radius: [4, 4, 0, 0] }}
          referenceLines={avg > 0 ? [{ y: avg, color: "gray.7", label: "Average", labelPosition: "insideTopRight", strokeDasharray: "4 4" }] : []}
          xAxisProps={{ interval: "preserveStartEnd", minTickGap: 28 }}
          yAxisProps={{ width: show === "spend" ? 64 : 48 }}
          maxBarWidth={28}
        />
      )}
    </Section>
  );
}

// ----------------------------------------------------------------- budget
const GROUP_TYPE: Record<keyof Consumption["groups"], string> = {
  people: "Person",
  teams: "Team",
  apps: "App",
  tools: "Tool",
  models: "AI model",
  cost_centres: "Cost centre",
};

function BudgetCard() {
  const me = useMe().data;
  const allowed = can(me, "budget:read");
  const q = useQuery({ queryKey: ["consumption"], queryFn: () => api.get<Consumption>("/usage/consumption"), enabled: allowed });
  const users = useQuery({ queryKey: ["users"], queryFn: () => api.get<UserView[]>("/users"), enabled: allowed && can(me, "keys:read") });
  if (!allowed) return null;
  const d = q.data;
  const when = d?.period === "DAILY" ? "today" : "this month";
  const name = (group: keyof Consumption["groups"], r: ConsumptionRow) =>
    r.name ??
    (group === "apps" ? (r.key.startsWith("app:") ? r.key.slice(4) : r.key) : group === "people" ? (users.data?.find((u) => u.id === r.key)?.name ?? r.key) : group === "tools" ? (TOOL_LABEL[r.key] ?? r.key) : r.key);
  const closest = d
    ? (Object.keys(d.groups) as (keyof Consumption["groups"])[])
        .flatMap((g) => d.groups[g].items.filter((r) => r.own).map((r) => ({ g, r })))
        .sort((a, b) => b.r.own!.used_pct - a.r.own!.used_pct)
        .slice(0, 3)
    : [];
  return (
    <Section
      title={`Budget ${when}`}
      actions={
        <Button component={Link} to="/budgets" variant="subtle" size="compact-sm" rightSection={<IconArrowRight size={14} />}>
          Budgets
        </Button>
      }
      h="100%"
    >
      <QueryState isLoading={q.isLoading} error={q.error}>
        {d && (
          <Stack gap="md">
            {d.company ? (
              <CompanyBudget d={d} />
            ) : (
              <Text size="sm" c="dimmed">
                No company budget. {money(d.spent_micros)} spent {when}.
              </Text>
            )}
            <div>
              <Text className="cp-overline" mb={8}>
                Closest to their own limit
              </Text>
              {closest.length === 0 ? (
                <Text size="sm" c="dimmed">
                  Nothing with a limit of its own has spent {when}.
                </Text>
              ) : (
                <Stack gap={12}>
                  {closest.map(({ g, r }) => (
                    <Box key={`${g}:${r.key}`}>
                      <Group justify="space-between" gap="sm" wrap="nowrap" mb={6}>
                        <Text size="sm" truncate>
                          <Text span fw={500} c={C.heading}>
                            {name(g, r)}
                          </Text>
                          <Text span c="dimmed" fz={12}>
                            {" "}
                            · {GROUP_TYPE[g]}
                          </Text>
                        </Text>
                        <Text size="sm" fw={600} className="tnum" c={meterTextColor(r.own!.used_pct)} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                          {r.own!.used_pct >= 80 && <IconAlertTriangle size={14} aria-hidden />}
                          {pctText(r.own!.used_pct, r.own!.spent_micros)}
                        </Text>
                      </Group>
                      <Meter value={r.own!.used_pct} label={`${name(g, r)}: ${pctText(r.own!.used_pct, r.own!.spent_micros)} of its own limit`} />
                    </Box>
                  ))}
                </Stack>
              )}
            </div>
          </Stack>
        )}
      </QueryState>
    </Section>
  );
}

function CompanyBudget({ d }: { d: Consumption }) {
  const c = d.company!;
  const used = c.spent_micros + c.reserved_micros;
  const expected = pace(d);
  const state: [Tone, string] = c.used_pct >= 100 ? ["crit", "Limit reached"] : c.used_pct > expected + 5 ? ["warn", "Ahead of pace"] : ["good", "On track"];
  const [tone, label] = state;
  const I = toneOf(tone === "good" ? "green" : tone === "warn" ? "orange" : "red")[1];
  return (
    <div>
      <Group justify="space-between" align="flex-end" gap="sm" wrap="nowrap">
        <div>
          <Text className="tnum" fz={26} lh="34px" fw={600} style={{ letterSpacing: "-0.02em" }}>
            {money(used)}
          </Text>
          <Text size="sm" c="dimmed" className="tnum">
            of {money(c.limit_micros)} · {c.hard ? "stops AI calls" : "alert only"}
          </Text>
        </div>
        <StatusBadge tone={tone} icon={I}>
          {label}
        </StatusBadge>
      </Group>
      <Box mt={12}>
        <Meter value={c.used_pct} height={10} marker={expected} label={`Company budget: ${pctText(c.used_pct)} used, expected by now ${Math.round(expected)}%`} />
      </Box>
      <Group justify="space-between" mt={6} fz={12} c="dimmed">
        <Text fz={12} c="dimmed" className="tnum">
          {pctText(c.used_pct, c.spent_micros)} used
        </Text>
        <Text fz={12} c="dimmed" className="tnum">
          <Box component="span" display="inline-block" w={2} h={10} mr={6} style={{ background: C.heading, verticalAlign: "-1px" }} aria-hidden />
          Expected by now {Math.round(expected)}%
        </Text>
      </Group>
    </div>
  );
}

// ------------------------------------------------------------- stopped
function StoppedCard({ o }: { o: Overview }) {
  // Reasons that read the same to a person (two checks that both mean "personal use") are one row.
  // The tooltip lists the codes behind it; Activity has the exact reason of every call.
  const byLabel = new Map<string, { value: number; codes: string[] }>();
  for (const [code, n] of Object.entries(o.refusals_by_reason)) {
    const label = reasonShort(code);
    const row = byLabel.get(label) ?? { value: 0, codes: [] };
    byLabel.set(label, { value: row.value + n, codes: [...row.codes, code] });
  }
  const rows = [...byLabel.entries()].sort((a, b) => b[1].value - a[1].value);
  const max = rows[0]?.[1].value ?? 0;
  const shown = rows.slice(0, 6);
  const rest = rows.slice(6).reduce((a, [, v]) => a + v.value, 0);
  return (
    <Section
      title="Why calls were stopped"
      actions={
        <Button component={Link} to="/activity" variant="subtle" size="compact-sm" rightSection={<IconArrowRight size={14} />}>
          Activity
        </Button>
      }
    >
      {rows.length === 0 ? (
        <EmptyState title="Nothing was stopped" icon={IconBan}>
          Every AI call in this period was allowed.
        </EmptyState>
      ) : (
        <Stack gap={14}>
          {shown.map(([label, v]) => (
            <RankBar key={label} label={<Tooltip label={v.codes.join(", ")}><span>{label}</span></Tooltip>} value={v.value} max={max} />
          ))}
          {rest > 0 && <RankBar label="Other reasons" value={rest} max={max} />}
        </Stack>
      )}
    </Section>
  );
}

// ------------------------------------------------------------ team spend
function TeamSpend({ days }: { days: string }) {
  const q = useQuery({
    queryKey: ["usage-breakdown", "project", days],
    queryFn: () => api.get<UsageBreakdown>(`/usage/breakdown?by=project&days=${days}`),
  });
  const items = q.data?.items ?? [];
  const total = items.reduce((a, i) => a + i.cost_micros, 0);
  const top = items.slice(0, 4);
  const other = items.slice(4).reduce((a, i) => a + i.cost_micros, 0);
  const parts = [
    ...top.map((i, n) => ({ key: i.key, value: i.cost_micros, color: SERIES[n]! })),
    ...(other > 0 ? [{ key: "Other", value: other, color: C.other }] : []),
  ].filter((x) => x.value > 0);
  return (
    <Section
      title="Spend by team"
      actions={
        <Button component={Link} to="/usage" variant="subtle" size="compact-sm" rightSection={<IconArrowRight size={14} />}>
          Usage
        </Button>
      }
    >
      <QueryState isLoading={q.isLoading} error={q.error}>
        {total === 0 ? (
          <EmptyState title="Nothing spent in this period" icon={IconCash} />
        ) : (
          <Stack gap="md">
            <Box role="img" aria-label={`Spend by team: ${parts.map((x) => `${x.key} ${Math.round((x.value / total) * 100)}%`).join(", ")}`} style={{ display: "flex", gap: 2, height: 28, borderRadius: 8, overflow: "hidden" }}>
              {parts.map((x) => (
                <Box key={x.key} style={{ flex: `${x.value} 1 0`, minWidth: 3, background: x.color }} />
              ))}
            </Box>
            <Stack gap={10}>
              {parts.map((x) => (
                <Group key={x.key} gap={10} wrap="nowrap">
                  <Box aria-hidden w={12} h={12} style={{ flex: "none", borderRadius: 3, background: x.color }} />
                  <Text size="sm" c={C.body} truncate style={{ flex: 1 }}>
                    {x.key}
                  </Text>
                  <Text size="sm" fw={600} className="tnum">
                    {money(x.value)}
                  </Text>
                  <Text size="sm" c="dimmed" className="tnum" w={52} ta="right">
                    {pctText((x.value / total) * 100, x.value)}
                  </Text>
                </Group>
              ))}
            </Stack>
          </Stack>
        )}
      </QueryState>
    </Section>
  );
}

// ------------------------------------------------------------- attention
function Attention({ o }: { o: Overview }) {
  const me = useMe().data;
  const keys = useQuery({ queryKey: ["keys"], queryFn: () => api.get<KeyView[]>("/keys"), enabled: can(me, "keys:read") });
  const consumption = useQuery({ queryKey: ["consumption"], queryFn: () => api.get<Consumption>("/usage/consumption"), enabled: can(me, "budget:read") });
  const now = Date.now();
  const expiring = (keys.data ?? []).filter((k) => k.status.toUpperCase() === "ACTIVE" && k.expires_at && new Date(k.expires_at).getTime() > now && new Date(k.expires_at).getTime() - now < 7 * 86_400_000);
  const company = consumption.data?.company;
  const items: { icon: Icon; tone: Tone; title: string; sub: string; to: string }[] = [];
  if (o.approvals_pending && (can(me, "approval:decide") || can(me, "audit:read")))
    items.push({ icon: IconChecklist, tone: "warn", title: `${o.approvals_pending} ${o.approvals_pending === 1 ? "request is" : "requests are"} waiting for approval`, sub: "Approvals", to: "/approvals" });
  if (o.answers_flagged)
    items.push({ icon: IconAlertTriangle, tone: "neutral", title: `${o.answers_flagged} ${o.answers_flagged === 1 ? "answer is" : "answers are"} worth a check`, sub: "The AI may have made something up. Nothing was blocked.", to: "/activity" });
  if (o.kill_switches_active)
    items.push({ icon: IconPower, tone: "crit", title: `${o.kill_switches_active} kill ${o.kill_switches_active === 1 ? "switch is" : "switches are"} on`, sub: "AI calls are stopped where it applies", to: "/killswitch" });
  if (company && company.used_pct >= 80)
    items.push({ icon: IconCash, tone: company.used_pct >= 100 ? "crit" : "warn", title: `Company budget ${pctText(company.used_pct)} used`, sub: `${money(company.spent_micros + company.reserved_micros)} of ${money(company.limit_micros)}`, to: "/budgets" });
  for (const a of o.alerts_recent.filter((x) => x.severity === "CRITICAL" || x.severity === "WARNING").slice(0, 3))
    items.push({ icon: IconAlertTriangle, tone: a.severity === "CRITICAL" ? "crit" : "warn", title: a.title || a.subject, sub: `${ago(a.created_at)} · ${a.subject}`, to: "/alerts" });
  if (expiring.length)
    items.push({ icon: IconKey, tone: "neutral", title: `${expiring.length} Captain ${expiring.length === 1 ? "key expires" : "keys expire"} this week`, sub: expiring.map((k) => k.label || k.key_id).slice(0, 2).join(", "), to: "/keys" });
  return (
    <Section title="Needs your attention" flush>
      {items.length === 0 ? (
        <EmptyState title="Nothing needs your attention" icon={IconChecklist}>
          Approvals, kill switches, budgets near their limit and expiring keys show up here.
        </EmptyState>
      ) : (
        <Box>
          {items.map((i, n) => (
            <UnstyledButton key={n} component={Link} to={i.to} className="cp-row" style={n === 0 ? { borderTop: 0 } : undefined}>
              <IconTile icon={i.icon} tone={i.tone} size={36} />
              <Box style={{ flex: 1, minWidth: 0 }}>
                <Text size="sm" fw={600} c={C.heading}>
                  {i.title}
                </Text>
                <Text fz={12} c="dimmed" truncate>
                  {i.sub}
                </Text>
              </Box>
              <IconArrowRight size={16} color={C.muted} aria-hidden style={{ alignSelf: "center" }} />
            </UnstyledButton>
          ))}
        </Box>
      )}
    </Section>
  );
}

// -------------------------------------------------------- recent activity
function RecentActivity() {
  const q = useQuery({
    queryKey: ["events-recent"],
    queryFn: () => api.get<{ total: number; items: EventItem[] }>("/events?days=7&limit=6"),
  });
  const items = q.data?.items ?? [];
  return (
    <Section
      title="Recent activity"
      flush
      actions={
        <Button component={Link} to="/activity" variant="subtle" size="compact-sm" rightSection={<IconArrowRight size={14} />}>
          View all
        </Button>
      }
    >
      <QueryState isLoading={q.isLoading} error={q.error}>
        {items.length === 0 ? (
          <EmptyState title="No AI activity in the last 7 days" icon={IconActivity} />
        ) : (
          <Box>
            {items.map((e, n) => {
              const [tone, I] = toneOf(e.outcome_tone);
              return (
                <Box key={e.event_id} className="cp-row" style={{ alignItems: "center", ...(n === 0 ? { borderTop: 0 } : {}) }}>
                  <Box style={{ flex: 1, minWidth: 0 }}>
                    <Text size="sm" c={C.heading} truncate>
                      <Text span fw={600}>
                        {e.who}
                      </Text>
                      {" · "}
                      <Text span c={C.body}>
                        {e.summary ?? e.headline}
                      </Text>
                    </Text>
                    <Text fz={12} c="dimmed" truncate>
                      {ago(e.recorded_at)}
                      {e.register_id ? ` · ${e.register_id}` : ""}
                      {e.cost_micros != null && e.charge !== "not_charged" ? ` · ${money(e.cost_micros)}` : ""}
                    </Text>
                  </Box>
                  <StatusBadge tone={tone} icon={I}>
                    {e.outcome}
                  </StatusBadge>
                </Box>
              );
            })}
          </Box>
        )}
      </QueryState>
    </Section>
  );
}
