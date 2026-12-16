import { BarChart } from "@mantine/charts";
import { Alert, Group, ScrollArea, Select, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconEye, IconFileImport, IconPlug } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, type ObservedUsage } from "../api";
import { PageHeader, QueryState, StatCard } from "../components/common";
import { EmptyState, Section, StatusBadge, Who } from "../components/ui";
import { money, sourceLabel } from "../format";
import { C } from "../theme";

// Not reported is "N/A", never $0; "partial" means some events had no cost, so it is a lower bound.
const cost = (micros: number | null, partial: boolean) =>
  micros === null ? "N/A" : partial ? `${money(micros)} (partial)` : money(micros);

const tokens = (i: number, o: number) => (i || o ? `${i.toLocaleString()} / ${o.toLocaleString()}` : "—");

export function ObservedPage() {
  const [days, setDays] = useState("30");
  const q = useQuery({ queryKey: ["observed", days], queryFn: () => api.get<ObservedUsage>(`/observed?days=${days}`) });
  const o = q.data;

  return (
    <>
      <PageHeader
        title="Observed usage"
        description="AI usage that happened outside Captain, reported by vendors and coding tools after the fact."
        actions={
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
        }
      />
      <QueryState isLoading={q.isLoading} error={q.error}>
        {o && o.totals.events === 0 ? (
          <Section>
            <EmptyState title="No observed usage in this period" icon={IconEye}>
              Import usage from an AI vendor, or install the coding-tool hook, to see AI use that does not go through Captain.
            </EmptyState>
          </Section>
        ) : (
          o && (
            <Stack gap="lg">
              <Alert color="yellow" icon={<IconEye size={18} />} title="Observed is not governed">
                {o.note}
              </Alert>
              <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
                <StatCard label="Observed events" value={o.totals.events.toLocaleString()} hint={`${o.totals.sources} ${o.totals.sources === 1 ? "source" : "sources"}`} />
                <StatCard
                  label="People and keys"
                  value={o.totals.principals.toLocaleString()}
                  hint={o.totals.unmapped_events ? `${o.totals.unmapped_events.toLocaleString()} events not matched to anyone in Captain` : "All matched to people in Captain"}
                  color={o.totals.unmapped_events ? "orange" : undefined}
                />
                <StatCard
                  label="Vendor-reported cost"
                  value={cost(o.totals.cost_micros, o.totals.cost_partial)}
                  hint={o.totals.cost_partial ? "Some events report no cost. Not added to governed spend" : "Not added to governed spend"}
                />
                <StatCard label="Governed spend, same period" value={money(o.governed_spend_micros)} hint="For comparison; the two may overlap" />
              </SimpleGrid>

              {o.daily.length > 0 && (
                <Section title="Observed events per day">
                  <BarChart
                    h={220}
                    data={o.daily}
                    dataKey="day"
                    series={[{ name: "events", color: "indigo.5", label: "Events" }]}
                    withLegend={false}
                    gridAxis="y"
                    tickLine="none"
                    strokeDasharray="0"
                    barProps={{ radius: [4, 4, 0, 0] }}
                    xAxisProps={{ interval: "preserveStartEnd", minTickGap: 28 }}
                    yAxisProps={{ width: 48 }}
                    maxBarWidth={28}
                  />
                </Section>
              )}

              <Section flush title="By source" description="Where the reports come from.">
                <ScrollArea>
                  <Table highlightOnHover miw={820}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Source</Table.Th>
                        <Table.Th>How it arrives</Table.Th>
                        <Table.Th ta="right">Events</Table.Th>
                        <Table.Th ta="right">People and keys</Table.Th>
                        <Table.Th ta="right">Tokens in / out</Table.Th>
                        <Table.Th ta="right">Cost (vendor)</Table.Th>
                        <Table.Th>Days covered</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {o.by_source.map((s) => (
                        <Table.Tr key={s.source}>
                          <Table.Td fw={500} c={C.heading}>
                            {sourceLabel(s.source)}
                          </Table.Td>
                          <Table.Td>
                            {s.kind === "hook" ? (
                              <StatusBadge tone="info" icon={IconPlug} size="sm">
                                Hook
                              </StatusBadge>
                            ) : (
                              <StatusBadge tone="violet" icon={IconFileImport} size="sm">
                                Import
                              </StatusBadge>
                            )}
                          </Table.Td>
                          <Table.Td ta="right">{s.events.toLocaleString()}</Table.Td>
                          <Table.Td ta="right">{s.principals.toLocaleString()}</Table.Td>
                          <Table.Td ta="right" c={C.secondary}>
                            {tokens(s.tokens_in, s.tokens_out)}
                          </Table.Td>
                          <Table.Td ta="right">{cost(s.cost_micros, s.cost_partial)}</Table.Td>
                          <Table.Td c={C.secondary} style={{ whiteSpace: "nowrap" }}>
                            {s.first_day === s.last_day ? s.first_day : `${s.first_day} to ${s.last_day}`}
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </ScrollArea>
              </Section>

              <Section
                flush
                title="Top people and keys"
                description="Identities that are not in the actor map appear as a short hash, never as the vendor's email or login."
              >
                <ScrollArea>
                  <Table highlightOnHover miw={760}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th>Person or key</Table.Th>
                        <Table.Th>Source</Table.Th>
                        <Table.Th ta="right">Events</Table.Th>
                        <Table.Th ta="right">Tokens in / out</Table.Th>
                        <Table.Th ta="right">Cost (vendor)</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {o.actors.map((a) => (
                        <Table.Tr key={`${a.source}|${a.principal}`}>
                          <Table.Td maw={320}>
                            <Group gap={8} wrap="nowrap">
                              <Who name={a.principal} />
                              {!a.mapped && (
                                <StatusBadge tone="serious" size="sm">
                                  Not matched
                                </StatusBadge>
                              )}
                            </Group>
                          </Table.Td>
                          <Table.Td c={C.secondary}>{sourceLabel(a.source)}</Table.Td>
                          <Table.Td ta="right">{a.events.toLocaleString()}</Table.Td>
                          <Table.Td ta="right" c={C.secondary}>
                            {tokens(a.tokens_in, a.tokens_out)}
                          </Table.Td>
                          <Table.Td ta="right">
                            <Text span size="sm" fw={a.cost_micros ? 600 : undefined} c={a.cost_micros ? C.heading : "dimmed"}>
                              {cost(a.cost_micros, a.cost_partial)}
                            </Text>
                          </Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </ScrollArea>
              </Section>
            </Stack>
          )
        )}
      </QueryState>
    </>
  );
}
