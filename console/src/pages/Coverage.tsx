import { Alert, Box, Group, ScrollArea, Select, SimpleGrid, Stack, Table, Text } from "@mantine/core";
import { IconAlertOctagon, IconCircleDashed, IconEye, IconInfoCircle, IconRadar, IconShieldCheck, type Icon } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { api, type Coverage } from "../api";
import { PageHeader, QueryState } from "../components/common";
import { EmptyState, KpiCard, Section, StatusBadge, Who } from "../components/ui";
import { pctText } from "../format";
import { C, TONES, type Tone } from "../theme";

const CLASSES = ["GOVERNED", "OBSERVED", "BYPASS_DETECTED", "UNOBSERVED"] as const;
type Cls = (typeof CLASSES)[number];
const META: Record<Cls, { label: string; tone: Tone; icon: Icon; help: string }> = {
  GOVERNED: { label: "Governed", tone: "good", icon: IconShieldCheck, help: "Checked by Captain before it happened" },
  OBSERVED: { label: "Observed only", tone: "info", icon: IconEye, help: "Seen afterwards, from vendor reports or hooks" },
  BYPASS_DETECTED: { label: "Bypass detected", tone: "crit", icon: IconAlertOctagon, help: "AI used around Captain" },
  UNOBSERVED: { label: "Unobserved", tone: "neutral", icon: IconCircleDashed, help: "Known gaps Captain cannot see" },
};

export function CoveragePage() {
  const [days, setDays] = useState("30");
  const q = useQuery({ queryKey: ["coverage", days], queryFn: () => api.get<Coverage>(`/coverage?days=${days}`) });
  const d = q.data;
  const share = (c: Cls) => d?.classes.find((x) => x.coverage === c);

  return (
    <>
      <PageHeader
        title="Coverage"
        description="How much AI activity Captain governs before it happens, versus only sees afterwards or suspects."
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
        {d && d.total_events === 0 ? (
          <Section>
            <EmptyState title="No activity in this period" icon={IconRadar}>
              Coverage shows up once AI calls go through Captain or usage is reported from outside it.
            </EmptyState>
          </Section>
        ) : (
          d && (
            <Stack gap="lg">
              <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing={20}>
                {CLASSES.map((c) => {
                  const x = share(c);
                  const m = META[c];
                  return (
                    <KpiCard
                      key={c}
                      label={m.label}
                      icon={m.icon}
                      value={(x?.events ?? 0).toLocaleString()}
                      valueColor={c === "BYPASS_DETECTED" && x?.events ? TONES.crit.text : undefined}
                      note={`${pctText(x?.share_pct ?? 0, x?.events ?? 0)} of events`}
                    />
                  );
                })}
              </SimpleGrid>

              <Section title="Where AI activity was seen" description={`${d.total_events.toLocaleString()} events in the last ${d.period_days} days`}>
                <Stack gap="md">
                  <Box
                    role="img"
                    aria-label={`Coverage: ${CLASSES.map((c) => `${META[c].label} ${share(c)?.share_pct ?? 0}%`).join(", ")}`}
                    style={{ display: "flex", gap: 2, height: 28, borderRadius: 8, overflow: "hidden", background: C.lineSoft }}
                  >
                    {CLASSES.filter((c) => (share(c)?.events ?? 0) > 0).map((c) => (
                      <Box key={c} style={{ flex: `${share(c)!.events} 1 0`, minWidth: 3, background: TONES[META[c].tone].fill }} />
                    ))}
                  </Box>
                  <SimpleGrid cols={{ base: 1, xs: 2, lg: 4 }} spacing="md">
                    {CLASSES.map((c) => (
                      <Group key={c} gap={10} wrap="nowrap" align="flex-start">
                        <Box aria-hidden w={12} h={12} mt={4} style={{ flex: "none", borderRadius: 3, background: TONES[META[c].tone].fill }} />
                        <Box miw={0}>
                          <Text size="sm" fw={500} c={C.heading}>
                            {META[c].label}{" "}
                            <Text span size="sm" c="dimmed" className="tnum">
                              {pctText(share(c)?.share_pct ?? 0, share(c)?.events ?? 0)}
                            </Text>
                          </Text>
                          <Text fz={12} c="dimmed">
                            {META[c].help}
                          </Text>
                        </Box>
                      </Group>
                    ))}
                  </SimpleGrid>
                </Stack>
              </Section>

              {d.note && (
                <Alert color="blue" icon={<IconInfoCircle size={18} />}>
                  {d.note}
                </Alert>
              )}

              <Section flush title="By channel">
                <CoverageTable rows={d.by_channel.map((r) => ({ key: r.channel, who: <Text size="sm" fw={500} c={C.heading}>{r.channel}</Text>, r }))} first="Channel" />
              </Section>

              <Section flush title="By person" description={`Top ${d.by_person.length}`}>
                <CoverageTable rows={d.by_person.map((r) => ({ key: r.principal_id, who: <Who name={r.principal_id} app={r.principal_id.startsWith("app:")} />, r }))} first="Person or service" />
              </Section>
            </Stack>
          )
        )}
      </QueryState>
    </>
  );
}

function CoverageTable({ rows, first }: { rows: { key: string; who: ReactNode; r: Record<Cls, number> }[]; first: string }) {
  if (rows.length === 0) return <EmptyState title="Nothing to show" />;
  return (
    <ScrollArea>
      <Table highlightOnHover miw={640}>
        <Table.Thead>
          <Table.Tr>
            <Table.Th>{first}</Table.Th>
            {CLASSES.map((c) => (
              <Table.Th key={c} ta="right">
                {META[c].label}
              </Table.Th>
            ))}
          </Table.Tr>
        </Table.Thead>
        <Table.Tbody>
          {rows.map(({ key, who, r }) => (
            <Table.Tr key={key}>
              <Table.Td maw={300}>{who}</Table.Td>
              {CLASSES.map((c) => (
                <Table.Td key={c} ta="right">
                  {!r[c] ? (
                    <Text span size="sm" c="dimmed">
                      –
                    </Text>
                  ) : c === "BYPASS_DETECTED" ? (
                    <StatusBadge tone="crit" icon={IconAlertOctagon} size="sm">
                      {r[c].toLocaleString()}
                    </StatusBadge>
                  ) : (
                    r[c].toLocaleString()
                  )}
                </Table.Td>
              ))}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </ScrollArea>
  );
}
