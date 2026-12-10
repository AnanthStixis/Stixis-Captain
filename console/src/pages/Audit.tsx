import { Alert, Box, Button, List, NumberInput, Paper, ScrollArea, Select, SimpleGrid, Stack, Table, Text, Title, Tooltip } from "@mantine/core";
import { IconCertificate, IconDownload, IconFileSpreadsheet, IconHistory, IconShieldCheck, type Icon } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";

import { api, download, type EventItem } from "../api";
import { can, useMe, useStixis } from "../App";
import { notifyError, PageHeader, QueryState } from "../components/common";
import { EmptyState, IconTile, Section, Who } from "../components/ui";
import { ago, when } from "../format";
import { C } from "../theme";
import { OutcomeBadge, TechnicalDetails } from "./Events";

interface Verify {
  ok: boolean;
  entries_checked: number;
  anchors_checked: number;
  problems: string[];
}

const FRAMEWORKS = [
  { value: "EU_AI_ACT", label: "EU AI Act" },
  { value: "ISO_42001", label: "ISO/IEC 42001" },
  { value: "NIST_AI_RMF", label: "NIST AI RMF" },
];

/** A card for one audit task: icon, title, what it does, and its controls. */
function ToolCard({ icon, title, description, children }: { icon: Icon; title: string; description: string; children: ReactNode }) {
  return (
    <Paper withBorder p={20} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <Box style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
        <IconTile icon={icon} tone="info" size={36} />
        <Box miw={0}>
          <Title order={3} fz={16} lh="24px">
            {title}
          </Title>
          <Text size="sm" c="dimmed" mt={2}>
            {description}
          </Text>
        </Box>
      </Box>
      <Box mt="auto">{children}</Box>
    </Paper>
  );
}

export function AuditPage() {
  const stixis = useStixis();
  const me = useMe().data;
  const [verify, setVerify] = useState<Verify | null>(null);
  const [busy, setBusy] = useState(false);
  const [framework, setFramework] = useState<string | null>("EU_AI_ACT");
  const [days, setDays] = useState<number | string>(30);
  const now = new Date();
  const [ym, setYm] = useState(`${now.getUTCFullYear()}-${now.getUTCMonth() + 1}`);
  const admin = useQuery({
    queryKey: ["admin-events"],
    queryFn: () => api.get<{ items: EventItem[] }>("/events?kind=admin&days=30&limit=100"),
  });
  const items = admin.data?.items ?? [];

  return (
    <>
      <PageHeader
        title={stixis ? "Audit" : "Audit & reports"}
        description={
          stixis
            ? "Who added, changed, bootstrapped, suspended, deleted, restored or destroyed which company, and who changed Stixis staff. Recorded in the tamper-evident evidence ledger."
            : "Verify the tamper-evident evidence ledger, export control-mapped evidence for auditors, and download reports."
        }
      />
      <Stack gap="lg">
        <SimpleGrid cols={{ base: 1, md: stixis ? 1 : 3 }} spacing={20}>
          <ToolCard icon={IconShieldCheck} title="Ledger integrity" description="Recomputes every hash, and checks every signature and every write-once anchor.">
            <Stack gap="sm">
              <Box>
                <Button
                  variant="default"
                  leftSection={<IconShieldCheck size={16} />}
                  loading={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      setVerify(await api.post<Verify>("/ledger/verify"));
                    } catch (e) {
                      notifyError(e);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  Verify now
                </Button>
              </Box>
              {verify && (
                <Alert color={verify.ok ? "green" : "red"} title={verify.ok ? "Ledger verified" : "Integrity problem found"}>
                  {verify.entries_checked.toLocaleString()} entries and {verify.anchors_checked.toLocaleString()} anchors checked.
                  {!verify.ok && (
                    <List size="xs" mt={4}>
                      {verify.problems.slice(0, 5).map((p) => (
                        <List.Item key={p}>{p}</List.Item>
                      ))}
                    </List>
                  )}
                </Alert>
              )}
            </Stack>
          </ToolCard>
          {!stixis && (
            <>
              <ToolCard
                icon={IconCertificate}
                title="Evidence export"
                description="A zip with per-control counts, the signed ledger entries and a manifest an auditor can verify on their own."
              >
                <Stack gap="sm">
                  <SimpleGrid cols={2} spacing="sm">
                    <Select label="Framework" data={FRAMEWORKS} value={framework} onChange={setFramework} allowDeselect={false} />
                    <NumberInput label="Days" min={1} max={3660} value={days} onChange={setDays} />
                  </SimpleGrid>
                  <Box>
                    <Button
                      variant="default"
                      leftSection={<IconDownload size={16} />}
                      disabled={!can(me, "audit:export")}
                      onClick={() => download(`/evidence?framework=${framework}&days=${days}`, "captain-evidence.zip").catch(notifyError)}
                    >
                      Download evidence
                    </Button>
                  </Box>
                </Stack>
              </ToolCard>
              <ToolCard
                icon={IconFileSpreadsheet}
                title="Monthly report"
                description="Usage, spend, refusals, incidents, approvals and top-risk systems: board-pack inputs."
              >
                <Stack gap="sm">
                  <Select
                    label="Month"
                    value={ym}
                    onChange={(v) => setYm(v ?? ym)}
                    allowDeselect={false}
                    data={Array.from({ length: 6 }, (_, i) => {
                      const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - i, 1));
                      return {
                        value: `${d.getUTCFullYear()}-${d.getUTCMonth() + 1}`,
                        label: d.toLocaleDateString(undefined, { year: "numeric", month: "long" }),
                      };
                    })}
                  />
                  <Box>
                    <Button
                      variant="default"
                      leftSection={<IconDownload size={16} />}
                      onClick={() => {
                        const [y, m] = ym.split("-");
                        download(`/reports/monthly?year=${y}&month=${m}&format=xlsx`, "captain-report.xlsx").catch(notifyError);
                      }}
                    >
                      Download XLSX
                    </Button>
                  </Box>
                </Stack>
              </ToolCard>
            </>
          )}
        </SimpleGrid>

        <Section flush title="Who changed what" description="Settings changes in the last 30 days, the newest first.">
          <QueryState isLoading={admin.isLoading} error={admin.error}>
            {items.length === 0 ? (
              <EmptyState title="No changes in the last 30 days" icon={IconHistory}>
                Changes to users, keys, budgets, policies and settings show up here.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={860}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th w={130}>When</Table.Th>
                      <Table.Th w={220}>Who</Table.Th>
                      <Table.Th>What changed</Table.Th>
                      <Table.Th w={190}>Result</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {items.map((e) => (
                      <Table.Tr key={e.event_id}>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          <Tooltip label={when(e.recorded_at)}>
                            <Text span size="sm" c={C.secondary}>
                              {ago(e.recorded_at)}
                            </Text>
                          </Tooltip>
                        </Table.Td>
                        <Table.Td maw={220}>
                          <Who name={e.who} app={e.principal_id?.startsWith("app:")} />
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm" c={C.heading}>
                            {e.headline}
                          </Text>
                          {e.why && (
                            <Text fz={12} c="dimmed">
                              Reason given: {e.why}
                            </Text>
                          )}
                          <TechnicalDetails e={e} compact />
                        </Table.Td>
                        <Table.Td>
                          <OutcomeBadge e={e} />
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
