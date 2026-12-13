import { Anchor, Box, Button, Group, ScrollArea, Table, Text } from "@mantine/core";
import { IconAlertTriangle, IconBan, IconChevronDown, IconChevronUp } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link } from "react-router-dom";

import { api, type Consumption, type ConsumptionRow, type LimitUse, type UserView } from "../api";
import { can, useMe } from "../App";
import { money, pctText, TOOL_LABEL } from "../format";
import { C, TONES } from "../theme";
import { QueryState } from "./common";
import { EmptyState, LineTabs, Meter, meterTextColor, Section } from "./ui";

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

function ownText(own: LimitUse): string {
  return `of ${money(own.limit_micros)} ${own.period === "DAILY" ? "a day" : "a month"}${own.hard ? "" : " (alert only)"}`;
}

/** Its own limit: meter, percent with a warning icon from 80%, and the limit. */
function OwnUse({ own }: { own: LimitUse }) {
  const I = own.used_pct >= 100 ? IconBan : IconAlertTriangle;
  return (
    <Group gap={10} wrap="nowrap">
      <Meter value={own.used_pct} width={96} label={`${pctText(own.used_pct, own.spent_micros)} ${ownText(own)}`} />
      <Text size="sm" fw={600} className="tnum" c={meterTextColor(own.used_pct)} style={{ display: "inline-flex", alignItems: "center", gap: 4, whiteSpace: "nowrap" }}>
        {own.used_pct >= 80 && <I size={14} aria-hidden />}
        {pctText(own.used_pct, own.spent_micros)}
      </Text>
      <Text fz={12} c="dimmed" style={{ whiteSpace: "nowrap" }}>
        {ownText(own)}
      </Text>
    </Group>
  );
}

/** The Usage page's "Budget used" card: this period's spend by person, team, app, tool, model
 * and cost centre, as a share of each one's own limit and of the company budget. */
export function ConsumptionPanel() {
  const me = useMe().data;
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
  // A person or app shows the name Captain holds for it (the server sends it with the row), so the
  // same person has the same name here, on Usage and in Activity.
  const label = (r: ConsumptionRow) =>
    r.name ??
    (current.value === "apps"
      ? r.key.startsWith("app:")
        ? r.key.slice(4)
        : r.key
      : current.value === "people"
        ? (users.data?.find((u) => u.id === r.key)?.name ?? r.key)
        : current.value === "tools"
          ? (TOOL_LABEL[r.key] ?? r.key)
          : r.key);
  const share = (r: ConsumptionRow) => (d?.company ? (r.pct_of_company ?? 0) : r.pct_of_spend);

  return (
    <Section
      flush
      title={`Budget used ${when}`}
      description={
        d && (
          <>
            {daily ? "Today" : `Since ${new Date(d.since).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`}
            {" · AI calls through Captain · Limits are set on "}
            <Anchor component={Link} to="/budgets" size="sm">
              Budgets
            </Anchor>
          </>
        )
      }
      actions={
        d &&
        (d.company ? (
          <Box miw={240}>
            <Group justify="space-between" gap="sm" mb={6} wrap="nowrap">
              <Text size="sm" c="dimmed">
                Company
              </Text>
              <Text size="sm" className="tnum">
                <b>{money(d.company.spent_micros + d.company.reserved_micros)}</b>
                <Text span c="dimmed">
                  {" "}
                  of {money(d.company.limit_micros)}
                </Text>
              </Text>
              <Text size="sm" fw={600} className="tnum" c={meterTextColor(d.company.used_pct)}>
                {pctText(d.company.used_pct, d.company.spent_micros)}
              </Text>
            </Group>
            <Meter value={d.company.used_pct} height={8} label={`Company budget ${pctText(d.company.used_pct)} used`} />
          </Box>
        ) : (
          <Text size="sm" c="dimmed">
            No company budget · {money(d.spent_micros)} spent {when}
          </Text>
        ))
      }
      footer={
        d &&
        rows.length > 0 && (
          <Group justify="space-between" gap="sm" wrap="wrap">
            <Group gap="xs">
              {rows.length > FIRST_ROWS && (
                <Button
                  variant="subtle"
                  size="compact-sm"
                  rightSection={all ? <IconChevronUp size={14} /> : <IconChevronDown size={14} />}
                  onClick={() => setAll(!all)}
                >
                  {all ? "Show fewer" : `Show all ${rows.length} ${current.label.toLowerCase()}`}
                </Button>
              )}
              {all && (group?.more ?? 0) > 0 && (
                <Text fz={12} c="dimmed">
                  and {group!.more} more with less spend
                </Text>
              )}
            </Group>
            {showOwn && (
              <Group gap={14} fz={12} c="dimmed" wrap="wrap">
                <Legend color={TONES.info.fill} text="Under 80%" />
                <Legend color={TONES.warn.fill} text="80% or more" icon={<IconAlertTriangle size={12} />} />
                <Legend color={TONES.crit.fill} text="100% or more" icon={<IconBan size={12} />} />
              </Group>
            )}
          </Group>
        )
      }
    >
      <QueryState isLoading={q.isLoading} error={q.error}>
        {d && (
          <>
            <LineTabs
              label="Budget used by"
              value={current.value}
              onChange={(v) => {
                setTab(v);
                setAll(false);
              }}
              items={tabs.map((t) => ({ value: t.value, label: t.label, count: d.groups[t.value].items.length + d.groups[t.value].more }))}
              style={{ paddingLeft: 20, paddingRight: 20 }}
            />
            {rows.length === 0 ? (
              <EmptyState title={`Nothing spent by ${current.label.toLowerCase()} ${when} yet`} />
            ) : (
              <ScrollArea>
                <Table miw={720}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th pl={20}>{current.singular}</Table.Th>
                      <Table.Th ta="right">Spent</Table.Th>
                      {showOwn && <Table.Th>Own limit used</Table.Th>}
                      <Table.Th w={220} pr={20}>
                        {d.company ? "Of company budget" : "Share of spend"}
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {shown.map((r) => (
                      <Table.Tr key={r.key}>
                        <Table.Td pl={20} fw={500} c={C.heading}>
                          {label(r)}
                        </Table.Td>
                        <Table.Td ta="right" style={{ whiteSpace: "nowrap" }}>
                          {money(r.spent_micros)}
                          {r.estimated_micros > 0 && (
                            <Text span fz={12} c="dimmed">
                              {" "}
                              (part est.)
                            </Text>
                          )}
                        </Table.Td>
                        {showOwn && (
                          <Table.Td>
                            {r.own ? (
                              <OwnUse own={r.own} />
                            ) : (
                              <Text fz={12} c="dimmed">
                                No limit of its own
                              </Text>
                            )}
                          </Table.Td>
                        )}
                        <Table.Td pr={20}>
                          <Group gap={10} wrap="nowrap">
                            <Meter value={share(r)} plain width={110} label={`${pctText(share(r), r.spent_micros)} ${d.company ? "of the company budget" : "of spend"}`} />
                            <Text size="sm" c={C.body} className="tnum" style={{ whiteSpace: "nowrap" }}>
                              {pctText(share(r), r.spent_micros)}
                            </Text>
                          </Group>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </>
        )}
      </QueryState>
    </Section>
  );
}

function Legend({ color, text, icon }: { color: string; text: string; icon?: ReactNode }) {
  return (
    <Group gap={6} wrap="nowrap">
      <Box aria-hidden w={10} h={10} style={{ borderRadius: 3, background: color }} />
      {icon}
      <Text span fz={12} c="dimmed">
        {text}
      </Text>
    </Group>
  );
}
