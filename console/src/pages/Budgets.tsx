import { ActionIcon, Autocomplete, Button, Group, Menu, Modal, NumberInput, ScrollArea, Select, SimpleGrid, Stack, Switch, Table, Text, VisuallyHidden } from "@mantine/core";
import { IconBell, IconBolt, IconDots, IconDownload, IconHandStop, IconPencil, IconPlus, IconTrash, IconWallet } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  api,
  download,
  type Budget,
  type KeyView,
  type Organization,
  type RegisterEntry,
  type UserView,
} from "../api";
import { can, useMe } from "../App";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
  ReasonModal,
  StatCard,
} from "../components/common";
import { EmptyState, Meter, meterTextColor, Section, StatusBadge, useNewFromAddress } from "../components/ui";
import { money, pctText } from "../format";
import { C, TONES } from "../theme";
import { SafeDeleteModal } from "../components/SafeDelete";
import { RateLimitsSection } from "./RateLimits";

/** "team:payments" -> ["Team", "payments"]; the whole company reads as one phrase. */
export function scopeParts(scope: string): [string, string] {
  const i = scope.indexOf(":");
  const kind = i < 0 ? scope : scope.slice(0, i);
  const target = i < 0 ? "" : scope.slice(i + 1);
  const KIND: Record<string, string> = {
    org: "Whole company",
    cost_centre: "Cost centre",
    team: "Team",
    project: "Team or project",
    principal: "Person or app",
    model: "AI model",
    app: "App",
    key: "Captain key",
    tool: "Tool",
    ptool: "One caller on a tool",
  };
  return [KIND[kind] ?? kind, kind === "org" ? "" : target];
}

export function ScopeCell({ scope }: { scope: string }) {
  const [kind, target] = scopeParts(scope);
  return (
    <div>
      <Text size="sm" fw={600} c={C.heading}>
        {target || kind}
      </Text>
      {target && (
        <Text fz={12} c="dimmed">
          {kind}
        </Text>
      )}
    </div>
  );
}

export function BudgetsPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["budgets"],
    queryFn: () => api.get<Budget[]>("/budgets"),
  });
  const [edit, setEdit] = useState(false);
  const [editing, setEditing] = useState<Budget | null>(null);
  const [removing, setRemoving] = useState<Budget | null>(null);
  const [override, setOverride] = useState<Budget | null>(null);
  const [extra, setExtra] = useState<number | string>(10);
  const used = (b: Budget) => (b.effective_limit_micros > 0 ? ((b.spent_micros + b.reserved_micros) / b.effective_limit_micros) * 100 : 0);
  const list = q.data ?? [];
  const near = list.filter((b) => used(b) >= 80 && used(b) < 100).length;
  const reached = list.filter((b) => used(b) >= 100).length;
  const writable = can(me, "budget:write");
  const overridable = can(me, "budget:override");
  useNewFromAddress(() => setEdit(true), writable);

  return (
    <>
      <PageHeader
        title="Budgets"
        description="A spending limit either stops AI calls when reached or only sends an alert. Every AI call needs at least one limit that stops calls."
        actions={
          <>
            <Button
              variant="default"
              leftSection={<IconDownload size={16} />}
              onClick={() =>
                download(
                  "/reports/chargeback?format=csv",
                  "captain-chargeback.csv",
                ).catch(notifyError)
              }
            >
              Chargeback CSV
            </Button>
            {writable && (
              <Button leftSection={<IconPlus size={16} />} onClick={() => setEdit(true)}>
                Set budget
              </Button>
            )}
          </>
        }
      />
      <Stack gap="lg">
        {list.length > 0 && (
          <SimpleGrid cols={{ base: 1, xs: 3 }} spacing={20}>
            <StatCard label="Spending limits" value={list.length} hint={`${list.filter((b) => b.hard).length} stop AI calls`} />
            <StatCard label="At 80% or more" value={near} color={near ? "yellow" : undefined} hint="Alerts have gone out" />
            <StatCard label="Limit reached" value={reached} color={reached ? "red" : undefined} hint="Calls stop where the limit stops calls" />
          </SimpleGrid>
        )}
        <Section flush title="Spending limits" description="Used includes money held for calls that are still running.">
          <QueryState isLoading={q.isLoading} error={q.error}>
            {list.length === 0 ? (
              <EmptyState
                title="No budgets yet"
                icon={IconWallet}
                action={
                  writable && (
                    <Button leftSection={<IconPlus size={16} />} onClick={() => setEdit(true)}>
                      Set budget
                    </Button>
                  )
                }
              >
                With budgets required, every AI call is refused until a budget exists.
              </EmptyState>
            ) : (
            <ScrollArea>
              <Table miw={900} highlightOnHover>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Applies to</Table.Th>
                    <Table.Th>Resets</Table.Th>
                    <Table.Th>When reached</Table.Th>
                    <Table.Th w={220}>Used</Table.Th>
                    <Table.Th ta="right">Spent</Table.Th>
                    <Table.Th ta="right">Reserved</Table.Th>
                    <Table.Th ta="right">Limit</Table.Th>
                    <Table.Th w={56}><VisuallyHidden>Actions</VisuallyHidden></Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {list.map((b) => {
                    const u = used(b);
                    return (
                      <Table.Tr key={b.bucket}>
                        <Table.Td>
                          <ScopeCell scope={b.scope} />
                        </Table.Td>
                        <Table.Td>{b.period === "DAILY" ? "Every day" : b.period === "MONTHLY" ? "Every month" : b.period}</Table.Td>
                        <Table.Td>
                          {b.hard ? (
                            <StatusBadge tone="info" icon={IconHandStop}>
                              Stops AI calls
                            </StatusBadge>
                          ) : (
                            <StatusBadge tone="neutral" icon={IconBell}>
                              Alert only
                            </StatusBadge>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Group gap={10} wrap="nowrap">
                            <Meter value={u} width={120} label={`${pctText(u)} used`} />
                            <Text size="sm" fw={600} className="tnum" c={meterTextColor(u)}>
                              {pctText(u, b.spent_micros)}
                            </Text>
                          </Group>
                        </Table.Td>
                        <Table.Td ta="right">{money(b.spent_micros)}</Table.Td>
                        <Table.Td ta="right">{money(b.reserved_micros)}</Table.Td>
                        <Table.Td ta="right">
                          <Text size="sm" fw={600} c={C.heading} className="tnum">
                            {money(b.effective_limit_micros)}
                          </Text>
                          {b.effective_limit_micros > b.limit_micros && (
                            <Text fz={12} c={TONES.warn.text}>
                              incl. override
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {(writable || overridable) && (
                            <Menu position="bottom-end" width={200}>
                              <Menu.Target>
                                <ActionIcon variant="subtle" color="gray" aria-label={`Actions for ${b.scope}`}>
                                  <IconDots size={18} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                {writable && (
                                  <Menu.Item leftSection={<IconPencil size={16} />} onClick={() => setEditing(b)}>
                                    Edit limit
                                  </Menu.Item>
                                )}
                                {overridable && (
                                  <Menu.Item leftSection={<IconBolt size={16} />} onClick={() => setOverride(b)}>
                                    Emergency override
                                  </Menu.Item>
                                )}
                                {writable && (
                                  <>
                                    <Menu.Divider />
                                    <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={() => setRemoving(b)}>
                                      Delete
                                    </Menu.Item>
                                  </>
                                )}
                              </Menu.Dropdown>
                            </Menu>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </ScrollArea>
            )}
          </QueryState>
        </Section>
        <RateLimitsSection />
      </Stack>
      <BudgetModal
        opened={edit}
        onClose={() => setEdit(false)}
        onSaved={() => qc.invalidateQueries({ queryKey: ["budgets"] })}
      />
      {editing && (
        <BudgetModal
          opened
          initial={editing}
          onClose={() => setEditing(null)}
          onSaved={() => qc.invalidateQueries({ queryKey: ["budgets"] })}
        />
      )}
      {removing && (
        <SafeDeleteModal
          what={`the spending limit for ${removing.scope}`}
          checkPath={`/budgets/delete-check?scope=${encodeURIComponent(removing.scope)}`}
          deletePath={`/budgets?scope=${encodeURIComponent(removing.scope)}`}
          effect="The limit is removed; spending already recorded stays in reports and the audit trail."
          details={(c) =>
            c.spent_micros ? (
              <Text size="sm">{money(c.spent_micros)} has been spent against it this period.</Text>
            ) : null
          }
          onClose={() => setRemoving(null)}
          onDeleted={() => qc.invalidateQueries({ queryKey: ["budgets"] })}
        />
      )}
      <ReasonModal
        opened={!!override}
        onClose={() => setOverride(null)}
        title={`Emergency override: ${override?.scope ?? ""}`}
        confirmLabel="Apply override"
        description={
          <Stack gap="xs">
            <Text size="sm">
              Raises this period's limit. The override and your reason are
              recorded and alerted.
            </Text>
            <NumberInput
              label="Extra (USD)"
              min={0.01}
              decimalScale={2}
              value={extra}
              onChange={setExtra}
            />
          </Stack>
        }
        onConfirm={async (reason) => {
          await api.post("/budgets/override", {
            scope: override!.scope,
            extra_micros: Math.round(Number(extra) * 1_000_000),
            reason,
          });
          notifyOk("Override applied");
          await qc.invalidateQueries({ queryKey: ["budgets"] });
        }}
      />
    </>
  );
}

const APPLIES = [
  { value: "org", label: "The whole company" },
  { value: "cost_centre", label: "A cost centre" },
  { value: "team", label: "A team" },
  { value: "project", label: "A team or project on keys" },
  { value: "principal", label: "One person or app" },
  { value: "model", label: "One model" },
];

export function BudgetModal({
  opened,
  onClose,
  onSaved,
  initial,
}: {
  opened: boolean;
  onClose: () => void;
  onSaved: () => void;
  initial?: Budget; // edit: what it applies to stays; period, limit and type change
}) {
  const org = useQuery({
    queryKey: ["organization"],
    queryFn: () => api.get<Organization>("/organization"),
    enabled: opened,
  });
  const reg = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
    enabled: opened,
  });
  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
    enabled: opened,
  });
  const keys = useQuery({
    queryKey: ["keys"],
    queryFn: () => api.get<KeyView[]>("/keys"),
    enabled: opened,
  });
  const models = useQuery({
    queryKey: ["registry", "model"],
    queryFn: () => api.get<{ alias: string }[]>("/registry/model"),
    enabled: opened,
  });
  const [kind, setKind] = useState<string>(initial?.scope.split(":")[0] ?? "org");
  const [target, setTarget] = useState(
    initial ? initial.scope.slice(initial.scope.indexOf(":") + 1) : "",
  );
  const [period, setPeriod] = useState<string | null>(initial?.period ?? "MONTHLY");
  const [usd, setUsd] = useState<number | string>(
    initial ? initial.limit_micros / 1_000_000 : 100,
  );
  const [hard, setHard] = useState(initial?.hard ?? true);
  const [busy, setBusy] = useState(false);
  const uniq = (xs: (string | null | undefined)[]) =>
    [...new Set(xs.filter((x): x is string => !!x))].sort();
  const options: Record<string, string[]> = {
    cost_centre: uniq((reg.data ?? []).map((r) => r.cost_centre)),
    team: uniq((users.data ?? []).map((u) => u.team)),
    project: uniq((keys.data ?? []).map((k) => k.project_id)),
    principal: uniq([
      ...(users.data ?? []).map((u) => u.id),
      ...(keys.data ?? []).map((k) => k.principal_id),
    ]),
    model: uniq((models.data ?? []).map((m) => m.alias)),
  };
  const value = initial
    ? target
    : kind === "org"
      ? (org.data?.org_id ?? "default")
      : target.trim();
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title={initial ? `Edit the limit for ${initial.scope}` : "Set a budget"}
      centered
    >
      <Stack>
        {!initial && (
        <Select
          label="Applies to"
          description="A company-wide limit is the simplest start."
          data={APPLIES}
          value={kind}
          onChange={(v) => {
            setKind(v ?? "org");
            setTarget("");
          }}
          allowDeselect={false}
        />
        )}
        {!initial && kind === "model" && (
          <Select
            label="Which model"
            placeholder="Choose a model"
            data={options.model}
            value={target || null}
            onChange={(v) => setTarget(v ?? "")}
            searchable
            nothingFoundMessage="Add it on Models & tools first"
          />
        )}
        {!initial && kind !== "org" && kind !== "model" && (
          <Autocomplete
            label="Which one"
            placeholder="Pick or type"
            data={options[kind] ?? []}
            value={target}
            onChange={setTarget}
          />
        )}
        <Select
          label="Resets"
          data={[
            { value: "DAILY", label: "Every day" },
            { value: "MONTHLY", label: "Every month" },
          ]}
          value={period}
          onChange={setPeriod}
          allowDeselect={false}
        />
        <NumberInput
          label="Limit (US$)"
          min={0.01}
          decimalScale={2}
          value={usd}
          onChange={setUsd}
        />
        <Switch
          label="Stop AI calls when the limit is reached (otherwise only alert)"
          checked={hard}
          onChange={(e) => setHard(e.currentTarget.checked)}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={!value || /\s/.test(value) || Number(usd) <= 0}
            onClick={async () => {
              setBusy(true);
              try {
                await api.put("/budgets", {
                  scope: `${kind}:${value}`,
                  period,
                  limit_micros: Math.round(Number(usd) * 1_000_000),
                  hard,
                });
                notifyOk("Budget saved");
                onSaved();
                onClose();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Save
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
