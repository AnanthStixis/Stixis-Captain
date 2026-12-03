import { Box, Group, ScrollArea, Select, SimpleGrid, Stack, Table, Text, Tooltip } from "@mantine/core";
import { IconBan, IconClock, IconRobot } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, type AgentRow } from "../api";
import { PageHeader, QueryState, StatCard, TierBadge } from "../components/common";
import { Code, EmptyState, Section, StatusBadge } from "../components/ui";
import { ago, when } from "../format";
import { C } from "../theme";
import { AUTONOMY_NAME } from "./Register";

export function AgentsPage() {
  const [days, setDays] = useState("30");
  const q = useQuery({ queryKey: ["agents", days], queryFn: () => api.get<AgentRow[]>(`/agents?days=${days}`) });
  const rows = q.data ?? [];
  const sum = (f: (a: AgentRow) => number) => rows.reduce((s, a) => s + f(a), 0);
  const refused = sum((a) => a.refused);
  const held = sum((a) => a.tools_held);

  return (
    <>
      <PageHeader
        title="Agents & systems"
        description="Each registered AI system: what it is allowed to use, and what it actually did. Evaluation is the average judge score (0 to 1) of the sampled Tier 1-2 calls, when live evaluation is on."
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
      <Stack gap="lg">
        {rows.length > 0 && (
          <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
            <StatCard label="AI systems" value={rows.filter((a) => a.active).length.toLocaleString()} hint={`${rows.length.toLocaleString()} registered`} />
            <StatCard label="AI calls" value={sum((a) => a.calls).toLocaleString()} hint={`Last ${days} days`} />
            <StatCard label="Refused" value={refused.toLocaleString()} color={refused ? "red" : undefined} />
            <StatCard label="Held for approval" value={held.toLocaleString()} color={held ? "yellow" : undefined} />
          </SimpleGrid>
        )}
        <Section flush title="Systems" description={q.data ? `What each system did in the last ${days} days` : undefined}>
          <QueryState isLoading={q.isLoading} error={q.error}>
            {rows.length === 0 ? (
              <EmptyState title="No AI systems registered" icon={IconRobot}>
                Add an AI use on the AI Register page; each one shows up here with what it did.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={1160}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>System</Table.Th>
                      <Table.Th>Risk and autonomy</Table.Th>
                      <Table.Th ta="right">Calls</Table.Th>
                      <Table.Th ta="right">Refused</Table.Th>
                      <Table.Th ta="right">Tools run</Table.Th>
                      <Table.Th ta="right">Held for approval</Table.Th>
                      <Table.Th ta="right">Evaluation</Table.Th>
                      <Table.Th>Allowed tools</Table.Th>
                      <Table.Th>Last active</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((a) => (
                      <Table.Tr key={a.id}>
                        <Table.Td maw={260}>
                          <Group gap={8} wrap="nowrap">
                            <Text size="sm" fw={500} c={C.heading} truncate>
                              {a.name}
                            </Text>
                            {!a.active && (
                              <StatusBadge tone="neutral" size="sm">
                                Retired
                              </StatusBadge>
                            )}
                          </Group>
                          <Text fz={12} c="dimmed" truncate>
                            {a.id} · owner {a.owner_id}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <TierBadge value={a.tier} />
                          <Text fz={12} c="dimmed" mt={4}>
                            {AUTONOMY_NAME[a.autonomy] ?? a.autonomy}
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right">{a.calls.toLocaleString()}</Table.Td>
                        <Table.Td ta="right">
                          {a.refused ? (
                            <StatusBadge tone="crit" icon={IconBan} size="sm">
                              {a.refused.toLocaleString()}
                            </StatusBadge>
                          ) : (
                            <Zero />
                          )}
                        </Table.Td>
                        <Table.Td ta="right">{a.tools_run.toLocaleString()}</Table.Td>
                        <Table.Td ta="right">
                          {a.tools_held ? (
                            <StatusBadge tone="warn" icon={IconClock} size="sm">
                              {a.tools_held.toLocaleString()}
                            </StatusBadge>
                          ) : (
                            <Zero />
                          )}
                        </Table.Td>
                        <Table.Td ta="right">
                          <EvalCell a={a} />
                        </Table.Td>
                        <Table.Td maw={240}>
                          {a.allowed_tools.length ? (
                            <Group gap={4}>
                              {a.allowed_tools.slice(0, 3).map((t) => (
                                <Code key={t}>{t}</Code>
                              ))}
                              {a.allowed_tools.length > 3 && (
                                <Tooltip label={a.allowed_tools.slice(3).join(", ")} multiline maw={280}>
                                  <Text span fz={12} c="dimmed">
                                    +{a.allowed_tools.length - 3} more
                                  </Text>
                                </Tooltip>
                              )}
                            </Group>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              None
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          {a.last_active ? (
                            <Tooltip label={when(a.last_active)}>
                              <Text span size="sm" c={C.secondary}>
                                {ago(a.last_active)}
                              </Text>
                            </Tooltip>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              Never
                            </Text>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Section>
      </Stack>
    </>
  );
}

function Zero() {
  return (
    <Text span size="sm" c="dimmed">
      0
    </Text>
  );
}

function EvalCell({ a }: { a: AgentRow }) {
  if (!a.eval_scored && !a.eval_failed) {
    return (
      <Text span size="sm" c="dimmed">
        —
      </Text>
    );
  }
  return (
    <Tooltip label={`${a.eval_scored} scored · ${a.eval_low} below threshold · ${a.eval_failed} judge failures`}>
      <Box style={{ display: "inline-flex", flexDirection: "column", alignItems: "flex-end", gap: 2 }}>
        {a.eval_mean !== null && (
          <StatusBadge tone={a.eval_low ? "serious" : "good"} size="sm">
            {a.eval_mean.toFixed(2)}
          </StatusBadge>
        )}
        {(a.eval_low > 0 || a.eval_failed > 0) && (
          <Text fz={12} c="dimmed">
            {[a.eval_low > 0 && `${a.eval_low} low`, a.eval_failed > 0 && `${a.eval_failed} failed`].filter(Boolean).join(" · ")}
          </Text>
        )}
      </Box>
    </Tooltip>
  );
}
