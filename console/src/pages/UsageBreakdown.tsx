import { ActionIcon, Button, Group, ScrollArea, Select, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconBan, IconChevronDown, IconChevronRight, IconDownload } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, type BrowserDetail, type UsageBreakdown, type UsageChannelRow, type UsageChannels, type UserView, type VendorUsage, type VendorUsageItem } from "../api";
import { PageHeader, QueryState, StatCard } from "../components/common";
import { ConsumptionPanel } from "../components/Consumption";
import { EmptyState, LineTabs, Meter, Section, StatusBadge } from "../components/ui";
import { money, moneyShort, pctText } from "../format";
import { C } from "../theme";

/** Tabs: who the spend belongs to. People and Apps both come from the key's owner
 * (an app's key belongs to "app:<name>"); Teams from the team chosen on the key. */
const DIMENSIONS = [
  { value: "people", by: "principal", label: "People", singular: "Person" },
  { value: "teams", by: "project", label: "Teams", singular: "Team" },
  { value: "apps", by: "principal", label: "Apps", singular: "App" },
  { value: "models", by: "model", label: "AI models", singular: "Model" },
];

type BrowserDetailRow = BrowserDetail["items"][number];

/** Browser rows with no person or team recorded are grouped under this key. */
const NONE = "__none__";

/** An application, agent or service account owns keys like a person does but is not one: it is an App.
 * The `app:` id is the older way to say the same thing. The principal type comes from the server. */
const NON_PERSON = new Set(["APPLICATION", "AGENT", "SERVICE_ACCOUNT"]);
const isApp = (key: string | null, type?: string | null) => (key ?? "").startsWith("app:") || NON_PERSON.has(type ?? "");


/** Sum one key's browser rows over platforms. Every figure is a recorded count. */
function sumBrowser(rows: BrowserDetailRow[]) {
  return { prompts: rows.reduce((a, r) => a + r.prompts, 0) };
}

export function UsageBreakdownPage() {
  const [tab, setTab] = useState("people");
  const [params] = useSearchParams();
  const [days, setDays] = useState(["1", "7", "30", "90"].find((d) => d === params.get("days")) ?? "30");
  const dim = DIMENSIONS.find((x) => x.value === tab) ?? DIMENSIONS[0]!;
  const by = dim.by;
  const q = useQuery({ queryKey: ["usage-breakdown", by, days], queryFn: () => api.get<UsageBreakdown>(`/usage/breakdown?by=${by}&days=${days}`) });
  const people = useQuery({ queryKey: ["users"], queryFn: () => api.get<UserView[]>("/users") });
  const raw = q.data;
  // The tab only chooses which rows the table shows. People and Apps split the same list by what each principal is.
  const inTab = (key: string | null, type?: string | null) =>
    tab === "apps" ? isApp(key, type) : tab === "people" ? !isApp(key, type) : true;
  const items = (raw?.items ?? []).filter((i) => inTab(i.key, i.type));
  const total = items.reduce((a, i) => a + i.cost_micros, 0);
  const d = raw && { ...raw, total_cost_micros: total, items: items.map((i) => ({ ...i, share_pct: total ? Math.round((i.cost_micros * 1000) / total) / 10 : 0 })) };
  const browser = useQuery({
    queryKey: ["usage-browser-detail", by, days],
    queryFn: () => api.get<BrowserDetail>(`/usage/breakdown?by=${by}&days=${days}&module=browser_detail`),
  });
  const browserRows = (browser.data?.items ?? []).filter((i) => inTab(i.key, i.type));
  // The name Captain holds for a person or app comes with the row, so a person has one name on every page.
  const names = new Map<string, string>();
  for (const i of raw?.items ?? []) if (i.name) names.set(i.key, i.name);
  for (const r of browser.data?.items ?? []) if (r.key && r.name) names.set(r.key, r.name);
  const label = (k: string) =>
    tab === "apps"
      ? (names.get(k) ?? (k.startsWith("app:") ? k.slice(4) : k))
      : tab === "people"
        ? (names.get(k) ?? people.data?.find((u) => u.id === k)?.name ?? k)
        : k;
  // The four cards cover everyone, whichever tab is open (the same calls Overview counts, over the same days).
  // They are read from the by-person list, which holds every call, and are not cut down by the tab.
  const kpi = useQuery({ queryKey: ["usage-breakdown", "principal", days], queryFn: () => api.get<UsageBreakdown>(`/usage/breakdown?by=principal&days=${days}`) });
  const dash = "—"; // unavailable is shown as a dash, never as 0
  // Which channel each row's governed calls came through (API, IDE, ...). Same calls as the gateway columns.
  const channels = useQuery({
    queryKey: ["usage-channels", by, days],
    queryFn: () => api.get<UsageChannels>(`/usage/breakdown?by=${by}&days=${days}&module=channels`),
  });
  const byChannel = new Map<string, UsageChannelRow[]>();
  for (const c of channels.data?.items ?? []) byChannel.set(c.key, [...(byChannel.get(c.key) ?? []), c]);
  // Governed channels with their call counts. Browser prompts have their own column, so they are not repeated here.
  const channelText = (key: string) =>
    (byChannel.get(key) ?? []).map((c) => `${c.channel} ${c.calls.toLocaleString()}`).join(" · ") || dash;
  // Tokens and cost the AI vendor reported (Claude Enterprise, ChatGPT Enterprise). People and models only; shown as
  // sub-rows under the same Tokens and Cost columns, never added to the gateway figures.
  const vendorGroup = tab === "people" ? "employee" : tab === "models" ? "model" : null;
  const vendor = useQuery({
    queryKey: ["usage-vendor", vendorGroup, days],
    enabled: vendorGroup !== null,
    queryFn: () => api.get<VendorUsage>(`/usage/breakdown?module=vendor&period=all&group=${vendorGroup}&days=${days}`),
  });
  const vendorRows = vendorGroup ? (vendor.data?.items ?? []) : [];
  const byVendor = new Map<string, VendorUsageItem[]>();
  for (const v of vendorRows) byVendor.set(v.key, [...(byVendor.get(v.key) ?? []), v]);
  const vendorKind = (t?: string | null) => (t?.includes("service") ? "service account" : t?.includes("api_key") ? "API key" : "user");
  const vendorName = (k: string) =>
    k.startsWith("vendor-unmapped:") ? `${(byVendor.get(k)?.[0]?.provider ?? "Vendor").replace(/ Enterprise$/, "")} ${vendorKind(byVendor.get(k)?.[0]?.actor_type)} not mapped (${k.slice(16)})` : label(k);
  const na = "N/A"; // the vendor did not report it
  const browserLabel = (k: string | null) =>
    k == null ? (tab === "models" ? "Not reported" : "Not attributed") : label(k);

  // One table: each person/team/model row carries its browser activity next to its gateway usage.
  // Gateway columns, the Spend and Tokens cards and the budget stay gateway-only; the browser adds a prompt count.
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (k: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (!n.delete(k)) n.add(k);
      return n;
    });
  const byKey = new Map<string, BrowserDetailRow[]>();
  for (const r of browserRows) byKey.set(r.key ?? NONE, [...(byKey.get(r.key ?? NONE) ?? []), r]);
  const govKeys = new Set((d?.items ?? []).map((i) => i.key));
  const browserOnly = [...byKey.entries()]
    .filter(([k]) => !govKeys.has(k))
    .sort(([a, x], [b, y]) => (a === NONE ? 1 : b === NONE ? -1 : sumBrowser(y).prompts - sumBrowser(x).prompts));
  const shown = new Set([...govKeys, ...byKey.keys()]);
  const vendorOnly = [...byVendor.keys()].filter((k) => !shown.has(k));
  const merged = [
    ...(d?.items ?? []).map((i) => ({ key: i.key, gov: i, browser: byKey.get(i.key) ?? [], vendor: byVendor.get(i.key) ?? [] })),
    ...browserOnly.map(([k, rs]) => ({ key: k, gov: null, browser: rs, vendor: byVendor.get(k) ?? [] })),
    ...vendorOnly.map((k) => ({ key: k, gov: null, browser: [] as BrowserDetailRow[], vendor: byVendor.get(k) ?? [] })),
  ];
  const hasVendor = vendorRows.length > 0;

  const hasBrowser = browserRows.length > 0; // no browser usage -> the page is exactly as before

  const k = kpi.data;
  const calls = k?.items.reduce((a, i) => a + i.calls, 0) ?? 0;
  const tokens = k?.items.reduce((a, i) => a + i.tokens_in + i.tokens_out, 0) ?? 0;
  const peopleWithUsage = k?.items.filter((i) => !isApp(i.key, i.type) && i.calls > 0).length ?? 0;

  return (
    <>
      <PageHeader
        title="Usage"
        description="AI calls, cost and budget use by person, team and app. Each call counts for the person or app that owns the Captain key and the team chosen on that key."
        actions={
          <>
            <Select
              aria-label="Period"
              value={days}
              onChange={(v) => setDays(v ?? "30")}
              allowDeselect={false}
              data={[
                { value: "1", label: "Last 24 hours" },
                { value: "7", label: "Last 7 days" },
                { value: "30", label: "Last 30 days" },
                { value: "90", label: "Last 90 days" },
              ]}
              w={160}
            />
            <Button component="a" variant="default" leftSection={<IconDownload size={16} />} href={`/admin/v1/usage/breakdown.csv?by=${by}&days=${days}&include=browser`} download>
              Download CSV
            </Button>
          </>
        }
      />
      <Stack gap="lg">
        {k && (
          <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
            <StatCard label="Spend" value={moneyShort(k.total_cost_micros)} hint={`Last ${k.period_days} days`} />
            <StatCard label="AI calls" value={calls.toLocaleString()} />
            <StatCard label="Tokens" value={tokens.toLocaleString()} hint="In and out" />
            <StatCard label="People with usage" value={peopleWithUsage.toLocaleString()} />
          </SimpleGrid>
        )}
        {/* The budget period (this month or today), not the period chosen above. */}
        <ConsumptionPanel />
        <Section flush title={`Usage by ${dim.label.toLowerCase()}`} description={d ? `Last ${d.period_days} days` : undefined}>
          <LineTabs
            label="Group by"
            value={tab}
            onChange={setTab}
            items={DIMENSIONS.map(({ value, label }) => ({ value, label }))}
            style={{ paddingLeft: 20, paddingRight: 20 }}
          />
          <QueryState isLoading={q.isLoading} error={q.error}>
            {d && merged.length === 0 ? (
              <EmptyState title="No AI calls in this period" />
            ) : (
              d && (
                <>
                  <ScrollArea>
                    <Table miw={hasBrowser || hasVendor ? 1300 : 1020} highlightOnHover>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>{dim.singular}</Table.Th>
                          <Table.Th ta="right">AI calls</Table.Th>
                          {by === "principal" && <Table.Th ta="right">Stopped</Table.Th>}
                          <Table.Th ta="right">Tokens in / out</Table.Th>
                          <Table.Th ta="right">Cost</Table.Th>
                          <Table.Th w={200}>Share of spend</Table.Th>
                          <Table.Th>Channels (calls)</Table.Th>
                          {hasBrowser && <Table.Th ta="right">Browser prompts</Table.Th>}
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {merged.map((r) => {
                          const i = r.gov;
                          const b = r.browser.length ? sumBrowser(r.browser) : null;
                          const isOpen = open.has(r.key);
                          const name = r.key === NONE ? browserLabel(null) : r.vendor.length && !i && !b ? vendorName(r.key) : label(r.key);
                          const expandable = !!b || r.vendor.length > 0;
                          return (
                            <Fragment key={r.key}>
                              <Table.Tr>
                                <Table.Td fw={500} c={C.heading}>
                                  <Group gap={6} wrap="nowrap">
                                    {expandable ? (
                                      <ActionIcon
                                        variant="subtle"
                                        size="sm"
                                        aria-label={b ? `Browser detail for ${name}` : `Detail for ${name}`}
                                        aria-expanded={isOpen}
                                        onClick={() => toggle(r.key)}
                                      >
                                        {isOpen ? <IconChevronDown size={14} /> : <IconChevronRight size={14} />}
                                      </ActionIcon>
                                    ) : (
                                      <span style={{ width: 22 }} />
                                    )}
                                    {name}
                                  </Group>
                                </Table.Td>
                                <Table.Td ta="right">{i ? i.calls.toLocaleString() : dash}</Table.Td>
                                {by === "principal" && (
                                  <Table.Td ta="right">
                                    {!i ? (
                                      dash
                                    ) : i.refused ? (
                                      <StatusBadge tone="crit" icon={IconBan} size="sm">
                                        {i.refused.toLocaleString()}
                                      </StatusBadge>
                                    ) : (
                                      <Text span size="sm" c="dimmed">
                                        0
                                      </Text>
                                    )}
                                  </Table.Td>
                                )}
                                <Table.Td ta="right" c={C.secondary}>
                                  {i ? `${i.tokens_in.toLocaleString()} / ${i.tokens_out.toLocaleString()}` : b ? "N/A" : dash}
                                  {i && (i.estimated_tokens ?? 0) > 0 && (
                                    <Text span fz={12} c="dimmed">
                                      {" "}
                                      part est.
                                    </Text>
                                  )}
                                </Table.Td>
                                <Table.Td ta="right">
                                  <Text span size="sm" fw={600} c={C.heading}>
                                    {i ? money(i.cost_micros) : b ? "N/A" : dash}
                                  </Text>
                                  {i && i.estimated_cost_micros > 0 && (
                                    <Text span fz={12} c="dimmed">
                                      {" "}
                                      part est.
                                    </Text>
                                  )}
                                </Table.Td>
                                <Table.Td>
                                  {i ? (
                                    <Group gap={10} wrap="nowrap">
                                      <Meter value={i.share_pct} plain width={110} label={`${i.share_pct}% of spend`} />
                                      <Text size="sm" className="tnum">
                                        {pctText(i.share_pct, i.cost_micros)}
                                      </Text>
                                    </Group>
                                  ) : (
                                    dash
                                  )}
                                </Table.Td>
                                <Table.Td c={C.secondary}>{channelText(r.key)}</Table.Td>
                                {hasBrowser && <Table.Td ta="right">{b ? b.prompts.toLocaleString() : dash}</Table.Td>}
                              </Table.Tr>
                              {isOpen &&
                                r.vendor.map((v) => (
                                  <Table.Tr key={`${r.key}|vendor|${v.model ?? v.key}`} bg="var(--mantine-color-gray-0)">
                                    <Table.Td pl={44} c={C.secondary}>
                                      {tab === "models" ? "All people" : (v.model ?? "Model not reported")}
                                      <Text span fz={12} c="dimmed">
                                        {" "}
                                        reported by {v.provider}
                                      </Text>
                                    </Table.Td>
                                    <Table.Td ta="right">{dash}</Table.Td>
                                    {by === "principal" && <Table.Td ta="right">{dash}</Table.Td>}
                                    <Table.Td ta="right" c={C.secondary}>
                                      {v.input_tokens == null && v.output_tokens == null
                                        ? na
                                        : `${(v.input_tokens ?? 0).toLocaleString()} / ${(v.output_tokens ?? 0).toLocaleString()}`}
                                      {v.cache_read_tokens != null && (
                                        <Text span fz={12} c="dimmed">
                                          {" "}
                                          · cache read {v.cache_read_tokens.toLocaleString()}
                                        </Text>
                                      )}
                                      {v.total_tokens != null && (
                                        <Text span fz={12} c="dimmed">
                                          {" "}
                                          total {v.total_tokens.toLocaleString()}
                                        </Text>
                                      )}
                                      {v.tokens_partial && (
                                        <Text span fz={12} c="dimmed">
                                          {" "}
                                          some not reported
                                        </Text>
                                      )}
                                    </Table.Td>
                                    <Table.Td ta="right">
                                      <Text span size="sm" fw={600} c={C.heading}>
                                        {v.cost_micros == null ? na : money(v.cost_micros)}
                                      </Text>
                                      {v.cost_partial && (
                                        <Text span fz={12} c="dimmed">
                                          {" "}
                                          some not reported
                                        </Text>
                                      )}
                                    </Table.Td>
                                    <Table.Td>{dash}</Table.Td>
                                    <Table.Td>{dash}</Table.Td>
                                    {hasBrowser && <Table.Td ta="right">{dash}</Table.Td>}
                                  </Table.Tr>
                                ))}
                              {isOpen &&
                                r.browser.map((x) => (
                                  <Table.Tr key={`${r.key}|${x.platform}`} bg="var(--mantine-color-gray-0)">
                                    <Table.Td pl={44} c={C.secondary}>
                                      {x.platform}
                                      <Text span fz={12} c="dimmed">
                                        {" "}
                                        ({x.blocked} blocked, {x.submitted} submitted)
                                      </Text>
                                    </Table.Td>
                                    <Table.Td colSpan={by === "principal" ? 6 : 5} />
                                    <Table.Td ta="right">{x.prompts.toLocaleString()}</Table.Td>
                                  </Table.Tr>
                                ))}
                            </Fragment>
                          );
                        })}
                      </Table.Tbody>
                    </Table>
                  </ScrollArea>
                  {hasVendor && (
                    <Text size="sm" c="dimmed" px={20} py={10}>
                      Rows marked &quot;reported by&quot; are the AI vendor&apos;s own figures (input and output tokens, total, and cost),
                      shown in the same Tokens and Cost columns. They are never added to the gateway figures, Spend or Share of spend.
                      A figure the vendor did not report shows N/A; Captain does not estimate it.
                      {vendorRows.some((v) => v.provider.includes("client-reported")) &&
                        " Rows marked client-reported come from the Codex app on the employee's computer: tokens only, no cost, and not confirmed by OpenAI."}
                      {vendor.data?.data_refreshed_at && ` Vendor data refreshed ${vendor.data.data_refreshed_at}.`}
                      {vendor.data?.truncated && " Showing the first 500 rows."}
                    </Text>
                  )}
                  {(d?.unattributed_refused ?? 0) > 0 && (
                    <Text size="sm" c="dimmed" px={20} py={10}>
                      {d!.unattributed_refused!.toLocaleString()} stopped {d!.unattributed_refused === 1 ? "call has" : "calls have"} no person or app (missing or wrong key).
                    </Text>
                  )}
                  {hasBrowser && (
                    <Text size="sm" c="dimmed" px={20} py={10}>
                      Browser prompts come from the Captain browser extension and are not model calls. Browsers expose no tokens or cost.
                      {browser.data?.truncated && " Showing the first 500 browser rows; the CSV has all of them."}
                    </Text>
                  )}
                </>
              )
            )}
          </QueryState>
        </Section>
      </Stack>
    </>  );
}
