import { Box, Button, Group, ScrollArea, Table, Text, Tooltip, VisuallyHidden } from "@mantine/core";
import {
  IconAlertTriangle,
  IconBan,
  IconCheck,
  IconChecks,
  IconCircleCheck,
  IconCircleDashed,
  IconClock,
  IconX,
  type Icon,
} from "@tabler/icons-react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Ticket } from "../api";
import { can, useMe } from "../App";
import { notifyOk, PageHeader, QueryState, ReasonModal } from "../components/common";
import { Code, EmptyState, LineTabs, Section, StatusBadge, Who } from "../components/ui";
import { ago, when } from "../format";
import { C, type Tone } from "../theme";

const STATES: { value: string; label: string; badge: string; tone: Tone; icon: Icon; empty: string }[] = [
  { value: "PENDING", label: "Waiting", badge: "Waiting", tone: "warn", icon: IconClock, empty: "Nothing is waiting for a decision." },
  { value: "APPROVED", label: "Approved", badge: "Approved", tone: "good", icon: IconCircleCheck, empty: "No approved actions are waiting to be used." },
  { value: "REJECTED", label: "Rejected", badge: "Rejected", tone: "crit", icon: IconBan, empty: "No actions were rejected." },
  { value: "CONSUMED", label: "Used", badge: "Approved and used", tone: "info", icon: IconChecks, empty: "No approvals have been used yet." },
  { value: "EXPIRED", label: "Expired", badge: "Expired", tone: "neutral", icon: IconCircleDashed, empty: "No approvals ran out of time." },
];

export function ApprovalsPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const [state, setState] = useState("PENDING");
  // One list per state (the Waiting one is shared with the menu count and the bell).
  const lists = useQueries({
    queries: STATES.map((s) => ({
      queryKey: ["approvals", s.value],
      queryFn: () => api.get<Ticket[]>(`/approvals?state=${s.value}`),
    })),
  });
  const at = STATES.findIndex((s) => s.value === state);
  const q = lists[at]!;
  const meta = STATES[at]!;
  const [act, setAct] = useState<{ t: Ticket; approve: boolean } | null>(null);
  const decide = can(me, "approval:decide");
  const pending = state === "PENDING";

  return (
    <>
      <PageHeader
        title="Approvals"
        description="High-autonomy agent actions held for a person's decision. An approval applies to the exact arguments, once; you cannot approve your own request."
      />
      <Section
        flush
        title="Requests"
        description={
          q.data
            ? `${q.data.length.toLocaleString()} ${meta.label.toLowerCase()}`
            : undefined
        }
      >
        <LineTabs
          label="State"
          value={state}
          onChange={setState}
          items={STATES.map((s, i) => ({ value: s.value, label: s.label, count: lists[i]?.data?.length ?? null }))}
          style={{ paddingLeft: 20, paddingRight: 20 }}
        />
        <QueryState isLoading={q.isLoading} error={q.error}>
          {q.data?.length === 0 ? (
            <EmptyState title={meta.empty} icon={meta.icon}>
              {pending ? "Agent actions that need a person's decision show up here, and in the bell at the top." : undefined}
            </EmptyState>
          ) : (
            <ScrollArea>
              <Table highlightOnHover miw={pending && decide ? 1080 : 940}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Action</Table.Th>
                    <Table.Th>Requested by</Table.Th>
                    <Table.Th>AI system</Table.Th>
                    <Table.Th>Approvers</Table.Th>
                    <Table.Th>{pending ? "Expires" : "Asked"}</Table.Th>
                    <Table.Th>State</Table.Th>
                    {pending && decide && (
                      <Table.Th w={210}>
                        <VisuallyHidden>Decide</VisuallyHidden>
                      </Table.Th>
                    )}
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {q.data?.map((t) => {
                    const mine = !!me && t.assigned_approvers.includes(me.id);
                    const s = STATES.find((x) => x.value === t.state);
                    return (
                      <Table.Tr key={t.ticket_id}>
                        <Table.Td maw={340}>
                          <Text size="sm" fw={500} c={C.heading}>
                            {t.action_summary}
                          </Text>
                          <Text fz={12} c="dimmed">
                            Asked {ago(t.created_at).toLowerCase()} · policy {t.policy_version}
                          </Text>
                        </Table.Td>
                        <Table.Td maw={240}>
                          <Who name={t.requested_by} app={t.requested_by.startsWith("app:")} />
                        </Table.Td>
                        <Table.Td>
                          <Code>{t.register_id}</Code>
                        </Table.Td>
                        <Table.Td maw={220}>
                          <Text size="sm">{t.assigned_approvers.join(", ") || "—"}</Text>
                          {t.escalated_at && (
                            <Box mt={4}>
                              <StatusBadge tone="serious" icon={IconAlertTriangle} size="sm">
                                Escalated
                              </StatusBadge>
                            </Box>
                          )}
                        </Table.Td>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          <Text span size="sm" c={C.secondary}>
                            {when(pending ? t.expires_at : t.created_at)}
                          </Text>
                        </Table.Td>
                        <Table.Td maw={260}>
                          <StatusBadge tone={s?.tone ?? "neutral"} icon={s?.icon} size="sm">
                            {s?.badge ?? t.state.toLowerCase()}
                          </StatusBadge>
                          {t.reason && (
                            <Text fz={12} c="dimmed" mt={4}>
                              {t.approver_id}: {t.reason}
                            </Text>
                          )}
                        </Table.Td>
                        {pending && decide && (
                          <Table.Td>
                            {t.state === "PENDING" && (
                              <Tooltip label="You are not an assigned approver" disabled={mine}>
                                <Group gap={8} wrap="nowrap">
                                  <Button
                                    size="xs"
                                    color="green"
                                    leftSection={<IconCheck size={14} />}
                                    disabled={!mine}
                                    onClick={() => setAct({ t, approve: true })}
                                  >
                                    Approve
                                  </Button>
                                  <Button
                                    size="xs"
                                    variant="default"
                                    leftSection={<IconX size={14} />}
                                    disabled={!mine}
                                    onClick={() => setAct({ t, approve: false })}
                                  >
                                    Reject
                                  </Button>
                                </Group>
                              </Tooltip>
                            )}
                          </Table.Td>
                        )}
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          )}
        </QueryState>
      </Section>
      <ReasonModal
        opened={!!act}
        onClose={() => setAct(null)}
        danger={act?.approve === false}
        title={act?.approve ? "Approve action" : "Reject action"}
        confirmLabel={act?.approve ? "Approve" : "Reject"}
        description={`${act?.t.action_summary} requested by ${act?.t.requested_by}. Policy ${act?.t.policy_version}. Policy, kill switch and budget are checked again when the agent uses the approval.`}
        onConfirm={async (reason) => {
          await api.post(`/approvals/${act!.t.ticket_id}/decide`, { approve: act!.approve, reason });
          notifyOk(act!.approve ? "Approved" : "Rejected");
          await qc.invalidateQueries({ queryKey: ["approvals"] });
        }}
      />
    </>
  );
}
