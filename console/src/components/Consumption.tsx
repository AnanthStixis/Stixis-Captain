import { Anchor, Button, Group, Paper, Progress, ScrollArea, SegmentedControl, Table, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";

import { api, type Consumption, type ConsumptionRow, type LimitUse, type UserView } from "../api";
import { can, useMe } from "../App";
import { money, pctText, TOOL_LABEL, usedColor } from "../format";
import { QueryState } from "./common";

type GroupName = keyof Consumption["groups"];

/** Who or what the spend belongs to. People and apps own Captain keys; a team is the team
 * chosen on the key; a tool is how the key connects (VS Code, browser extension, ...). */
const TABS: { value: GroupName; label: string; singular: string }[] = [
  { value: "people", label: "People", singular: "Person" },
  { value: "teams", label: "Teams", singular: "Team" },
  { value: "apps", label: "Apps", singular: "App" },
  { value: "tools", label: "Tools", singular: "Connected through" },
  { value: "models", label: "AI models", singular: "Model" },
  { value: "cost_centres", label: "Cost centres", singular: "Cost centre" },
];

const FIRST_ROWS = 5;

function UseBar({ value, color, text }: { value: number; color?: string; text: string }) {
  return (
    <Group gap="xs" wrap="nowrap">
      <Progress value={Math.min(100, value)} color={color} w={110} aria-label={text} />
      <Text size="xs" c="dimmed" style={{ whiteSpace: "nowrap" }}>
        {text}
      </Text>
    </Group>
  );
}

function ownText(own: LimitUse): string {
  return `${pctText(own.used_pct)} of ${money(own.limit_micros)} ${own.period === "DAILY" ? "a day" : "a month"}${own.hard ? "" : " (alert only)"}`;
}

/** Activity's "Budget used" panel: this period's spend by person, team, app, tool, model and
 * cost centre, as a share of the company budget and of each one's own limit. */
export function ConsumptionPanel() {
  const me = useMe().data;
  const nav = useNavigate();
  const allowed = can(me, "budget:read");
  const [tab, setTab] = useState<GroupName>("people");
  const [all, setAll] = useState(false);
  const q = useQuery({
    queryKey: ["consumption"],
    queryFn: () => api.get<Consumption>("/usage/consumption"),
    enabled: allowed,
  });
  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
    enabled: allowed && can(me, "keys:read"),
  });
  if (!allowed) return null;

  const d = q.data;
  const daily = d?.period === "DAILY";
  const when = daily ? "today" : "this month";
  // Cost centres only matter where a company budgets by them or has spend on them.
  const tabs = TABS.filter((t) => t.value !== "cost_centres" || (d?.groups.cost_centres.items.length ?? 0) > 0);
  const current = tabs.find((t) => t.value === tab) ?? tabs[0]!;
  const group = d?.groups[current.value];
  const rows = group?.items ?? [];
  const shown = all ? rows : rows.slice(0, FIRST_ROWS);
  const showOwn = rows.some((r) => r.own);
  const label = (k: string) =>
    current.value === "apps"
      ? k.slice(4)
      : current.value === "people"
        ? (users.data?.find((u) => u.id === k)?.name ?? k)
        : current.value === "tools"
          ? (TOOL_LABEL[k] ?? k)
          : k;
  const share = (r: ConsumptionRow) => (d?.company ? (r.pct_of_company ?? 0) : r.pct_of_spend);

  return (
    <Paper withBorder p="md" radius="md" mb="md">
      <QueryState isLoading={q.isLoading} error={q.error}>
        {d && (
          <>
            <Group justify="space-between" align="flex-start" wrap="wrap" gap="sm">
              <div>
                <Text fw={600}>Budget used {when}</Text>
                <Text size="xs" c="dimmed">
                  {daily
                    ? "Today"
                    : `Since ${new Date(d.since).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`}
                  {" · AI calls through Captain · Limits are set on "}
                  <Anchor size="xs" onClick={() => nav("/budgets")}>
                    Budgets
                  </Anchor>
                </Text>
              </div>
              {d.company ? (
                <Group gap="xs" wrap="nowrap">
                  <Text size="sm">
                    Company: {money(d.company.spent_micros + d.company.reserved_micros)} of {money(d.company.limit_micros)}
                  </Text>
                  <Progress
                    value={Math.min(100, d.company.used_pct)}
                    color={usedColor(d.company.used_pct)}
                    w={140}
                    aria-label={`Company budget ${pctText(d.company.used_pct)} used`}
                  />
                  <Text size="sm" fw={600}>
                    {pctText(d.company.used_pct, d.company.spent_micros)}
                  </Text>
                </Group>
              ) : (
                <Text size="sm" c="dimmed">
                  No company budget · {money(d.spent_micros)} spent {when}
                </Text>
              )}
            </Group>
            <SegmentedControl
              mt="sm"
              size="xs"
              value={current.value}
              onChange={(v) => {
                setTab(v as GroupName);
                setAll(false);
              }}
              data={tabs.map(({ value, label }) => ({ value, label }))}
              aria-label="Budget used by"
            />
            {rows.length === 0 ? (
              <Text size="sm" c="dimmed" ta="center" py="md">
                Nothing spent by {current.label.toLowerCase()} {when} yet.
              </Text>
            ) : (
              <ScrollArea>
                <Table miw={620} mt="xs" verticalSpacing={6}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>{current.singular}</Table.Th>
                      <Table.Th ta="right">Spent</Table.Th>
                      {showOwn && <Table.Th w={280}>Own limit used</Table.Th>}
                      <Table.Th w={200}>{d.company ? "Of company budget" : "Share of spend"}</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {shown.map((r) => (
                      <Table.Tr key={r.key}>
                        <Table.Td>{label(r.key)}</Table.Td>
                        <Table.Td ta="right" style={{ whiteSpace: "nowrap" }}>
                          {money(r.spent_micros)}
                          {r.estimated_micros > 0 ? " (part est.)" : ""}
                        </Table.Td>
                        {showOwn && (
                          <Table.Td>
                            {r.own ? (
                              <UseBar value={r.own.used_pct} color={usedColor(r.own.used_pct)} text={ownText(r.own)} />
                            ) : (
                              <Text size="xs" c="dimmed">
                                No limit of its own
                              </Text>
                            )}
                          </Table.Td>
                        )}
                        <Table.Td>
                          <UseBar value={share(r)} text={pctText(share(r), r.spent_micros)} />
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
            {(rows.length > FIRST_ROWS || (group?.more ?? 0) > 0) && (
              <Group gap="xs" mt={4}>
                {rows.length > FIRST_ROWS && (
                  <Button variant="subtle" size="compact-xs" onClick={() => setAll(!all)}>
                    {all ? "Show fewer" : `Show all ${rows.length}`}
                  </Button>
                )}
                {all && (group?.more ?? 0) > 0 && (
                  <Text size="xs" c="dimmed">
                    and {group!.more} more with less spend
                  </Text>
                )}
              </Group>
            )}
          </>
        )}
      </QueryState>
    </Paper>
  );
}
