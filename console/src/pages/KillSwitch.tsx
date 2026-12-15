import { Alert, Button, Group, ScrollArea, Select, Stack, Table, Text, TextInput, Tooltip, VisuallyHidden } from "@mantine/core";
import { IconPlayerPlay, IconPower, IconShieldCheck } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type KillEntry } from "../api";
import { can, useMe } from "../App";
import { notifyOk, PageHeader, QueryState, ReasonModal } from "../components/common";
import { Code, EmptyState, Section, StatusBadge, Who } from "../components/ui";
import { ago, when } from "../format";
import { C } from "../theme";

const SCOPES = [
  { value: "org", label: "Entire organisation" },
  { value: "register", label: "AI system (AI Register)" },
  { value: "application", label: "Application" },
  { value: "project", label: "Team" },
  { value: "principal", label: "Person, agent or app" },
  { value: "key", label: "Captain key" },
  { value: "model", label: "Model" },
  { value: "tool", label: "Tool" },
  { value: "mcp_server", label: "MCP server" },
  { value: "channel", label: "Channel (API, MCP, IDE, BROWSER, …)" },
];
const scopeLabel = (s: string) => SCOPES.find((x) => x.value === s)?.label.replace(/ \(.*\)$/, "") ?? s;

export function KillSwitchPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["killswitch"], queryFn: () => api.get<KillEntry[]>("/killswitch") });
  const [scope, setScope] = useState<string | null>("model");
  const [target, setTarget] = useState("");
  const [confirm, setConfirm] = useState<"on" | KillEntry | null>(null);
  const write = can(me, "killswitch:write");
  const n = q.data?.length ?? 0;
  const models = useQuery({
    queryKey: ["registry", "model"],
    queryFn: () => api.get<{ alias: string }[]>("/registry/model"),
    enabled: write && scope === "model",
  });

  return (
    <>
      <PageHeader
        title="Kill switch"
        description="Stops new AI calls at once, on every Captain instance. Stopping a person or agent also cancels their pending approvals; stopping a key revokes it."
      />
      <Stack gap="lg">
        {write && (
          <Section
            title="Stop AI calls now"
            description="Pick what to stop. Matching calls are refused right away (KILL_SWITCH_ACTIVE) until someone releases the switch."
          >
            <Group align="flex-end" wrap="wrap" gap="sm">
              <Select label="What to stop" data={SCOPES} value={scope} onChange={(v) => { setScope(v); setTarget(""); }} allowDeselect={false} w={{ base: "100%", xs: 260 }} />
              {scope === "model" ? (
                <Select
                  label="Which model"
                  placeholder="Choose a model"
                  data={(models.data ?? []).map((m) => m.alias)}
                  value={target || null}
                  onChange={(v) => setTarget(v ?? "")}
                  searchable
                  w={{ base: "100%", xs: 280 }}
                />
              ) : (
                <TextInput
                  label="Which one"
                  placeholder="e.g. AI-0042, org-1"
                  value={target}
                  onChange={(e) => setTarget(e.currentTarget.value)}
                  w={{ base: "100%", xs: 280 }}
                />
              )}
              <Button color="red" leftSection={<IconPower size={16} />} disabled={!scope || !target.trim()} onClick={() => setConfirm("on")}>
                Activate
              </Button>
            </Group>
          </Section>
        )}
        <Section
          flush
          title="Active kill switches"
          description={q.data ? (n ? `${n} active. Matching calls are being refused.` : "None active.") : undefined}
          actions={
            n > 0 && (
              <StatusBadge tone="crit" icon={IconPower}>
                {n} active
              </StatusBadge>
            )
          }
        >
          <QueryState isLoading={q.isLoading} error={q.error}>
            {n === 0 ? (
              <EmptyState title="No kill switches active" icon={IconShieldCheck}>
                All AI calls run normally.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={860}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>What is stopped</Table.Th>
                      <Table.Th>Which one</Table.Th>
                      <Table.Th>Reason</Table.Th>
                      <Table.Th>Stopped by</Table.Th>
                      <Table.Th>Since</Table.Th>
                      {write && (
                        <Table.Th w={120}>
                          <VisuallyHidden>Release</VisuallyHidden>
                        </Table.Th>
                      )}
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {q.data?.map((k) => (
                      <Table.Tr key={`${k.scope}:${k.target}`}>
                        <Table.Td>
                          <StatusBadge tone="crit" icon={IconPower} size="sm">
                            {scopeLabel(k.scope)}
                          </StatusBadge>
                        </Table.Td>
                        <Table.Td>
                          <Code>{k.target}</Code>
                        </Table.Td>
                        <Table.Td maw={320}>
                          <Text size="sm">{k.reason}</Text>
                        </Table.Td>
                        <Table.Td maw={220}>
                          <Who name={k.actor_id} />
                        </Table.Td>
                        <Table.Td style={{ whiteSpace: "nowrap" }}>
                          <Tooltip label={when(k.activated_at)}>
                            <Text span size="sm" c={C.secondary}>
                              {ago(k.activated_at)}
                            </Text>
                          </Tooltip>
                        </Table.Td>
                        {write && (
                          <Table.Td>
                            <Button size="xs" variant="default" leftSection={<IconPlayerPlay size={14} />} onClick={() => setConfirm(k)}>
                              Release
                            </Button>
                          </Table.Td>
                        )}
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Section>
      </Stack>
      <ReasonModal
        opened={confirm !== null}
        onClose={() => setConfirm(null)}
        danger={confirm === "on"}
        title={confirm === "on" ? "Activate kill switch" : "Release kill switch"}
        confirmLabel={confirm === "on" ? "Activate now" : "Release"}
        description={
          <Stack gap={8}>
            {confirm === "on" ? (
              <Alert color="red" icon={<IconPower size={18} />}>
                Stop all AI calls for {scope ? scopeLabel(scope).toLowerCase() : ""} <b>{target}</b>, on every Captain instance.
              </Alert>
            ) : (
              <Text size="sm">
                Allow AI calls for {scopeLabel((confirm as KillEntry | null)?.scope ?? "").toLowerCase()} <b>{(confirm as KillEntry | null)?.target}</b> again.
              </Text>
            )}
            {confirm !== "on" && (
              <Text size="xs" c="dimmed">
                Releasing is recorded before it takes effect; if the record cannot be written, it is refused.
              </Text>
            )}
          </Stack>
        }
        onConfirm={async (reason) => {
          if (confirm === "on") await api.post("/killswitch", { scope, target: target.trim(), reason });
          else if (confirm) await api.post("/killswitch/release", { scope: confirm.scope, target: confirm.target, reason });
          notifyOk(confirm === "on" ? "Kill switch active" : "Kill switch released");
          setTarget("");
          await qc.invalidateQueries({ queryKey: ["killswitch"] });
        }}
      />
    </>
  );
}
