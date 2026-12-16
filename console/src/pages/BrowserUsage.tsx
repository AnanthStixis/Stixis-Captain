import { ActionIcon, Badge, Paper, ScrollArea, Select, SimpleGrid, Stack, Table, Text, VisuallyHidden } from "@mantine/core";
import { IconChevronDown, IconChevronRight } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { Fragment, useState } from "react";

import { api, type BrowserUsage, type BrowserUsageEmployee, type BrowserUsageStats } from "../api";
import { PageHeader, QueryState, StatCard } from "../components/common";
import { EmptyState } from "../components/ui";
import { when } from "../format";

// Page-level totals. Every figure is a count Captain recorded.
export function browserTotals(employees: BrowserUsageEmployee[]) {
  return {
    employees: employees.length,
    prompts: employees.reduce((a, e) => a + e.prompts, 0),
    blocked: employees.reduce((a, e) => a + e.blocked, 0),
    submitted: employees.reduce((a, e) => a + e.submitted, 0),
  };
}

function StatsCells({ r }: { r: BrowserUsageStats }) {
  return (
    <>
      <Table.Td ta="right">{r.prompts.toLocaleString()}</Table.Td>
      <Table.Td ta="right">{r.allowed.toLocaleString()}</Table.Td>
      <Table.Td ta="right">
        {r.blocked ? (
          <Badge color="red" variant="light">
            {r.blocked}
          </Badge>
        ) : (
          0
        )}
      </Table.Td>
      <Table.Td ta="right">{r.submitted.toLocaleString()}</Table.Td>
      <Table.Td ta="right" c="dimmed" title="A browser does not expose tokens">
        N/A
      </Table.Td>
      <Table.Td ta="right" c="dimmed" title="A browser does not expose cost">
        N/A
      </Table.Td>
    </>
  );
}

const HEADS = ["Prompts", "Allowed", "Blocked", "Submitted", "Tokens in / out", "Cost"];

function Heads({ first }: { first: string }) {
  return (
    <Table.Thead>
      <Table.Tr>
        <Table.Th>{first}</Table.Th>
        {HEADS.map((h) => (
          <Table.Th key={h} ta="right">
            {h}
          </Table.Th>
        ))}
      </Table.Tr>
    </Table.Thead>
  );
}

export function BrowserUsagePage() {
  const [days, setDays] = useState("7");
  const [open, setOpen] = useState<Set<string>>(new Set());
  // Days are cut in this browser's own time zone (India is +330 minutes from UTC).
  const tz = -new Date().getTimezoneOffset();
  const q = useQuery({
    queryKey: ["browser-usage", days, tz],
    queryFn: () => api.get<BrowserUsage>(`/usage/breakdown?module=browser&days=${days}&tz_offset_minutes=${tz}`),
  });
  const d = q.data;
  const t = d ? browserTotals(d.employees) : null;
  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });

  return (
    <>
      <PageHeader
        title="Browser usage"
        description="What employees do in ChatGPT, Claude, Gemini and Microsoft Copilot through the Captain browser extension: prompts allowed, blocked and submitted. Tokens and cost are N/A: a browser does not expose them, and Captain never estimates them."
        actions={
          <Select
            aria-label="Period"
            value={days}
            onChange={(v) => setDays(v ?? "7")}
            data={[
              { value: "1", label: "Last 24 hours" },
              { value: "7", label: "Last 7 days" },
              { value: "30", label: "Last 30 days" },
            ]}
            w={170}
          />
        }
      />
      <Stack>
        <QueryState isLoading={q.isLoading} error={q.error}>
          {d && d.employees.length === 0 && <EmptyState title="No browser usage in this period." />}
          {d && t && d.employees.length > 0 && (
            <>
              <SimpleGrid cols={{ base: 2, md: 3 }}>
                <StatCard label="Employees" value={t.employees.toLocaleString()} />
                <StatCard label="Prompts" value={t.prompts.toLocaleString()} hint={`${t.blocked.toLocaleString()} blocked`} />
                <StatCard label="Submitted" value={t.submitted.toLocaleString()} hint="allowed and sent to the site" />
              </SimpleGrid>
              <Paper withBorder p="md" radius="md">
                <ScrollArea>
                  <Table miw={760} highlightOnHover>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th w={40}><VisuallyHidden>Details</VisuallyHidden></Table.Th>
                        <Table.Th>Employee</Table.Th>
                        {HEADS.map((h) => (
                          <Table.Th key={h} ta="right">
                            {h}
                          </Table.Th>
                        ))}
                        <Table.Th>Last used</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {d.employees.map((e) => {
                        const isOpen = open.has(e.principal_id);
                        return (
                          <Fragment key={e.principal_id}>
                            <Table.Tr>
                              <Table.Td>
                                <ActionIcon
                                  variant="subtle"
                                  aria-label={isOpen ? "Hide days" : "Show days"}
                                  onClick={() => toggle(e.principal_id)}
                                >
                                  {isOpen ? <IconChevronDown size={16} /> : <IconChevronRight size={16} />}
                                </ActionIcon>
                              </Table.Td>
                              <Table.Td>
                                <Text fw={600}>{e.display_name}</Text>
                                <Text size="xs" c="dimmed">
                                  {e.principal_id}
                                </Text>
                              </Table.Td>
                              <StatsCells r={e} />
                              <Table.Td>{when(e.last_used)}</Table.Td>
                            </Table.Tr>
                            {isOpen && (
                              <Table.Tr>
                                <Table.Td />
                                <Table.Td colSpan={8}>
                                  <Stack gap="md" py="xs">
                                    <div>
                                      <Text size="sm" fw={600} mb={4}>
                                        By day
                                      </Text>
                                      <Table withTableBorder>
                                        <Heads first="Date" />
                                        <Table.Tbody>
                                          {[...e.daily].reverse().map((x) => (
                                            <Table.Tr key={x.date}>
                                              <Table.Td>{x.date}</Table.Td>
                                              <StatsCells r={x} />
                                            </Table.Tr>
                                          ))}
                                        </Table.Tbody>
                                      </Table>
                                    </div>
                                    <div>
                                      <Text size="sm" fw={600} mb={4}>
                                        By platform
                                      </Text>
                                      <Table withTableBorder>
                                        <Heads first="Platform" />
                                        <Table.Tbody>
                                          {e.platforms.map((x) => (
                                            <Table.Tr key={x.platform}>
                                              <Table.Td>{x.platform}</Table.Td>
                                              <StatsCells r={x} />
                                            </Table.Tr>
                                          ))}
                                        </Table.Tbody>
                                      </Table>
                                    </div>
                                  </Stack>
                                </Table.Td>
                              </Table.Tr>
                            )}
                          </Fragment>
                        );
                      })}
                    </Table.Tbody>
                  </Table>
                </ScrollArea>
              </Paper>
              <Text size="xs" c="dimmed">
                Days are cut in this browser&apos;s time zone. Every figure is a count recorded by the Captain browser
                extension. Tokens and cost are N/A: a browser does not expose them, and Captain never estimates them.
              </Text>
            </>
          )}
        </QueryState>
      </Stack>
    </>
  );
}
