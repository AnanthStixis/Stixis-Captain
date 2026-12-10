import { Button, Group, ScrollArea, Select, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconBan, IconDownload } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, type UsageBreakdown, type UserView } from "../api";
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

export function UsageBreakdownPage() {
  const [tab, setTab] = useState("people");
  const [days, setDays] = useState("30");
  const dim = DIMENSIONS.find((x) => x.value === tab) ?? DIMENSIONS[0]!;
  const by = dim.by;
  const q = useQuery({ queryKey: ["usage-breakdown", by, days], queryFn: () => api.get<UsageBreakdown>(`/usage/breakdown?by=${by}&days=${days}`) });
  const people = useQuery({ queryKey: ["users"], queryFn: () => api.get<UserView[]>("/users") });
  const raw = q.data;
  const items = (raw?.items ?? []).filter((i) =>
    tab === "apps" ? i.key.startsWith("app:") : tab === "people" ? !i.key.startsWith("app:") : true,
  );
  const total = items.reduce((a, i) => a + i.cost_micros, 0);
  const d = raw && { ...raw, total_cost_micros: total, items: items.map((i) => ({ ...i, share_pct: total ? Math.round((i.cost_micros * 1000) / total) / 10 : 0 })) };
  const label = (k: string) =>
    tab === "apps" ? k.slice(4) : tab === "people" ? (people.data?.find((u) => u.id === k)?.name ?? k) : k;
  const calls = d?.items.reduce((a, i) => a + i.calls, 0) ?? 0;
  const tokens = d?.items.reduce((a, i) => a + i.tokens_in + i.tokens_out, 0) ?? 0;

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
                { value: "7", label: "Last 7 days" },
                { value: "30", label: "Last 30 days" },
                { value: "90", label: "Last 90 days" },
              ]}
              w={160}
            />
            <Button component="a" variant="default" leftSection={<IconDownload size={16} />} href={`/admin/v1/usage/breakdown.csv?by=${by}&days=${days}`} download>
              Download CSV
            </Button>
          </>
        }
      />
      <Stack gap="lg">
        {d && (
          <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
            <StatCard label="Spend" value={moneyShort(d.total_cost_micros)} hint={`Last ${d.period_days} days`} />
            <StatCard label="AI calls" value={calls.toLocaleString()} />
            <StatCard label="Tokens" value={tokens.toLocaleString()} hint="In and out" />
            <StatCard label={`${dim.label} with usage`} value={d.items.length.toLocaleString()} />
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
            {d && d.items.length === 0 ? (
              <EmptyState title="No AI calls in this period" />
            ) : (
              d && (
                <ScrollArea>
                  <Table miw={820} highlightOnHover>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>{dim.singular}</Table.Th>
                        <Table.Th ta="right">AI calls</Table.Th>
                        {by === "principal" && <Table.Th ta="right">Stopped</Table.Th>}
                        <Table.Th ta="right">Tokens in / out</Table.Th>
                        <Table.Th ta="right">Cost</Table.Th>
                        <Table.Th w={200}>Share of spend</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {d.items.map((i) => (
                        <Table.Tr key={i.key}>
                          <Table.Td fw={500} c={C.heading}>
                            {label(i.key)}
                          </Table.Td>
                          <Table.Td ta="right">{i.calls.toLocaleString()}</Table.Td>
                          {by === "principal" && (
                            <Table.Td ta="right">
                              {i.refused ? (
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
                            {`${i.tokens_in.toLocaleString()} / ${i.tokens_out.toLocaleString()}`}
                            {(i.estimated_tokens ?? 0) > 0 && (
                              <Text span fz={12} c="dimmed">
                                {" "}
                                part est.
                              </Text>
                            )}
                          </Table.Td>
                          <Table.Td ta="right">
                            <Text span size="sm" fw={600} c={C.heading}>
                              {money(i.cost_micros)}
                            </Text>
                            {i.estimated_cost_micros > 0 && (
                              <Text span fz={12} c="dimmed">
                                {" "}
                                part est.
                              </Text>
                            )}
                          </Table.Td>
                          <Table.Td>
                            <Group gap={10} wrap="nowrap">
                              <Meter value={i.share_pct} plain width={110} label={`${i.share_pct}% of spend`} />
                              <Text size="sm" className="tnum">
                                {pctText(i.share_pct, i.cost_micros)}
                              </Text>
                            </Group>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </ScrollArea>
              )
            )}
          </QueryState>
        </Section>
      </Stack>
    </>
  );
}
