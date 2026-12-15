import {
  ActionIcon,
  Alert,
  Box,
  Button,
  Group,
  Menu,
  Modal,
  MultiSelect,
  ScrollArea,
  Select,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Text,
  Textarea,
  TextInput,
  Tooltip,
  VisuallyHidden,
} from "@mantine/core";
import {
  IconArchive,
  IconBook2,
  IconCircleCheck,
  IconCircleDashed,
  IconDots,
  IconPencil,
  IconPlus,
  IconRestore,
  IconScale,
  IconSearch,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { SafeDeleteModal } from "../components/SafeDelete";
import { AttributesInput, attributesToText, textToAttributes } from "../components/Attributes";
import { api, ApiError, type RegisterEntry, type UserView } from "../api";
import { can, useMe } from "../App";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
  TierBadge,
} from "../components/common";
import {
  Code,
  EmptyState,
  matches,
  QuickViews,
  SearchBox,
  Section,
  StatusBadge,
  useNewFromAddress,
  useUrlSearch,
  Who,
} from "../components/ui";
import { C } from "../theme";

/** Risk levels in plain words (the checks follow policies/captain/data.json). */
const TIERS = [
  {
    value: "TIER_1",
    label: "Critical",
    help: "Strictest checks; every agent action needs approval. Regulated or customer-impacting uses.",
  },
  {
    value: "TIER_2",
    label: "High",
    help: "Blocks secrets and prompt attacks, hides personal data, agent actions need approval.",
  },
  {
    value: "TIER_3",
    label: "Medium (recommended)",
    help: "Hides personal data, records secrets and prompt attacks; risky agent actions need approval.",
  },
  {
    value: "TIER_4",
    label: "Low",
    help: "Light checks, for experiments with no sensitive data.",
  },
];
/** Autonomy levels in plain words, where an agent's level is shown. */
export const AUTONOMY_NAME: Record<string, string> = {
  A0: "Answers questions only",
  A1: "Suggests; a person does the action",
  A2: "Does low-risk steps itself",
  A3: "Acts on its own; a person can step in",
  A4: "Fully autonomous agent",
};

type View = "all" | "active" | "retired";
const VIEWS: { value: View; label: string; test: (e: RegisterEntry) => boolean }[] = [
  { value: "all", label: "All", test: () => true },
  { value: "active", label: "Active", test: (e) => e.active },
  { value: "retired", label: "Retired", test: (e) => !e.active },
];

export function RegisterPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
  });
  const people = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
    enabled: can(me, "keys:read"),
  });
  const nameOf = (id: string) =>
    people.data?.find((u) => u.id === id)?.name ?? id;
  const [edit, setEdit] = useState<RegisterEntry | "new" | null>(null);
  const [retiring, setRetiring] = useState<RegisterEntry | null>(null);
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();
  const write = can(me, "register:write");
  useNewFromAddress(() => setEdit("new"), write);

  const all = q.data ?? [];
  const test = VIEWS.find((v) => v.value === view)!.test;
  const rows = all.filter(
    (e) =>
      test(e) &&
      matches(
        search,
        e.id,
        e.name,
        e.purpose,
        e.owner_id,
        nameOf(e.owner_id),
        e.cost_centre,
        ...e.allowed_models,
      ),
  );
  const filtered = !!search.trim() || view !== "all";

  const restore = async (e: RegisterEntry) => {
    try {
      await api.put(`/register/${e.id}`, { entry: { ...e, active: true }, approval_ref: null });
      notifyOk(`${e.name} is active again`);
      await qc.invalidateQueries({ queryKey: ["register"] });
    } catch (err) {
      notifyError(err);
    }
  };

  return (
    <>
      <PageHeader
        title="AI Register"
        description="The approved ways your company uses AI (for example a coding assistant or a support chatbot). Each has an owner, a risk level and the models it may use; Captain applies the matching checks to every key that belongs to it."
        actions={
          write && (
            <Button
              leftSection={<IconPlus size={16} />}
              onClick={() => setEdit("new")}
            >
              Add an AI use
            </Button>
          )
        }
      />
      <Section
        flush
        title="AI uses"
        description={
          q.data
            ? `${all.length.toLocaleString()} registered, ${all.filter((e) => e.active).length.toLocaleString()} active`
            : undefined
        }
        actions={
          <SearchBox
            label="Search AI uses"
            placeholder="Search name, owner or model"
            value={search}
            onChange={setSearch}
          />
        }
      >
        <Box px={20} py={14}>
          <QuickViews
            label="Show"
            value={view}
            onChange={setView}
            items={VIEWS.map((v) => ({
              value: v.value,
              label: v.label,
              count: q.data ? all.filter(v.test).length : null,
            }))}
          />
        </Box>
        <Box style={{ borderTop: `1px solid ${C.lineSoft}` }}>
          <QueryState isLoading={q.isLoading} error={q.error}>
            {all.length === 0 ? (
              <EmptyState
                title="No AI uses yet"
                icon={IconBook2}
                action={
                  write && (
                    <Button
                      leftSection={<IconPlus size={16} />}
                      onClick={() => setEdit("new")}
                    >
                      Add an AI use
                    </Button>
                  )
                }
              >
                Describe each approved way of using AI, for example "Coding
                assistant". Every Captain key belongs to one.
              </EmptyState>
            ) : rows.length === 0 ? (
              <EmptyState
                title="No AI uses match"
                icon={IconSearch}
                action={
                  filtered && (
                    <Button
                      variant="default"
                      onClick={() => {
                        setSearch("");
                        setView("all");
                      }}
                    >
                      Clear search
                    </Button>
                  )
                }
              >
                Try another name, owner or model.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={1040}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>AI use</Table.Th>
                      <Table.Th>Risk level</Table.Th>
                      <Table.Th>Owner</Table.Th>
                      <Table.Th>Models</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th w={56}>
                        <VisuallyHidden>Actions</VisuallyHidden>
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((e) => (
                      <Table.Tr key={e.id}>
                        <Table.Td maw={320}>
                          <Group gap={8} wrap="nowrap">
                            <Text size="sm" fw={500} c={C.heading}>
                              {e.name}
                            </Text>
                            <Code>{e.id}</Code>
                          </Group>
                          {e.purpose && (
                            <Text fz={12} c="dimmed" mt={2} lineClamp={2}>
                              {e.purpose}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Stack gap={4} align="flex-start">
                            <TierBadge value={e.risk_tier} />
                            {e.eu_ai_act_high_risk && (
                              <StatusBadge tone="crit" icon={IconScale} size="sm">
                                EU high-risk
                              </StatusBadge>
                            )}
                          </Stack>
                        </Table.Td>
                        <Table.Td maw={240}>
                          <Who name={nameOf(e.owner_id)} sub={e.cost_centre ? `Cost centre: ${e.cost_centre}` : undefined} />
                        </Table.Td>
                        <Table.Td maw={240}>
                          {e.allowed_models.length ? (
                            <Group gap={4}>
                              {e.allowed_models.slice(0, 3).map((m) => (
                                <Code key={m}>{m}</Code>
                              ))}
                              {e.allowed_models.length > 3 && (
                                <Tooltip label={e.allowed_models.slice(3).join(", ")} multiline maw={280}>
                                  <Text span fz={12} c="dimmed">
                                    +{e.allowed_models.length - 3} more
                                  </Text>
                                </Tooltip>
                              )}
                            </Group>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              None yet
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {e.active ? (
                            <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
                              Active
                            </StatusBadge>
                          ) : (
                            <StatusBadge tone="neutral" icon={IconCircleDashed} size="sm">
                              Retired
                            </StatusBadge>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {write && (
                            <Menu position="bottom-end" width={190}>
                              <Menu.Target>
                                <ActionIcon
                                  variant="subtle"
                                  color="gray"
                                  aria-label={`Actions for ${e.name}`}
                                >
                                  <IconDots size={18} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                <Menu.Item
                                  leftSection={<IconPencil size={16} />}
                                  onClick={() => setEdit(e)}
                                >
                                  Edit
                                </Menu.Item>
                                <Menu.Divider />
                                {e.active ? (
                                  <Menu.Item
                                    color="red"
                                    leftSection={<IconArchive size={16} />}
                                    onClick={() => setRetiring(e)}
                                  >
                                    Retire
                                  </Menu.Item>
                                ) : (
                                  <Menu.Item
                                    leftSection={<IconRestore size={16} />}
                                    onClick={() => void restore(e)}
                                  >
                                    Restore
                                  </Menu.Item>
                                )}
                              </Menu.Dropdown>
                            </Menu>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
            )}
          </QueryState>
        </Box>
      </Section>
      {retiring && (
        <SafeDeleteModal
          what={`the AI use ${retiring.name}`}
          actionLabel="Retire"
          checkPath={`/register/${encodeURIComponent(retiring.id)}/delete-check`}
          deletePath={`/register/${encodeURIComponent(retiring.id)}`}
          effect="No new keys can be made for it. It is kept, with its history, and can be restored."
          onClose={() => setRetiring(null)}
          onDeleted={() => qc.invalidateQueries({ queryKey: ["register"] })}
        />
      )}
      {edit && (
        <EntryModal
          entry={edit === "new" ? null : edit}
          taken={all.map((x) => x.id)}
          onClose={() => setEdit(null)}
        />
      )}
    </>
  );
}

function newId(name: string, taken: string[]): string {
  const base =
    "AI-" +
    (name
      .toUpperCase()
      .replace(/[^A-Z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 24) || "USE");
  let id = base;
  for (let i = 2; taken.includes(id); i++) id = `${base}-${i}`;
  return id;
}

export function EntryModal({
  entry,
  taken,
  onClose,
}: {
  entry: RegisterEntry | null;
  taken: string[];
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const me = useMe().data;
  const isNew = entry === null;
  const users = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
  });
  const modelsQ = useQuery({
    queryKey: ["registry", "model"],
    queryFn: () => api.get<{ alias: string; active?: boolean }[]>("/registry/model"),
  });
  const register = useQuery({
    queryKey: ["register"],
    queryFn: () => api.get<RegisterEntry[]>("/register"),
  });
  const [name, setName] = useState(entry?.name ?? "");
  const [purpose, setPurpose] = useState(entry?.purpose ?? "");
  const [owner, setOwner] = useState<string | null>(
    entry?.owner_id ?? me?.id ?? null,
  );
  const [costCentre, setCostCentre] = useState(entry?.cost_centre ?? "");
  const [tier, setTier] = useState(entry?.risk_tier ?? "TIER_3");
  const autonomy = entry?.autonomy ?? "A1"; // not asked here; an existing level is kept
  const [models, setModels] = useState<string[]>(entry?.allowed_models ?? []);
  const [highRisk, setHighRisk] = useState(entry?.eu_ai_act_high_risk ?? false);
  const [active, setActive] = useState(entry?.active ?? true);
  const [attrs, setAttrs] = useState(attributesToText(entry?.attributes));
  const [approval, setApproval] = useState("");
  const [needsApproval, setNeedsApproval] = useState(false);
  const [busy, setBusy] = useState(false);
  const [centreSearch, setCentreSearch] = useState("");
  // Cost centres already in use, plus the one being typed so a new one can be added.
  const centres = [...new Set(["general", ...(register.data ?? []).map((r) => r.cost_centre), costCentre])]
    .filter(Boolean)
    .sort((a, b) => a.localeCompare(b));
  const typed = centreSearch.trim();
  const centreData = [
    ...centres.map((c) => ({ value: c, label: c })),
    ...(typed && !centres.some((c) => c.toLowerCase() === typed.toLowerCase())
      ? [{ value: typed, label: typed }]
      : []),
  ];
  // Models added on Models & tools, plus any this AI use already has.
  const modelNames = [
    ...new Set([...(modelsQ.data ?? []).filter((m) => m.active !== false).map((m) => m.alias), ...models]),
  ].filter(Boolean);
  const owners = (users.data ?? [])
    .filter((u) => u.active)
    .map((u) => ({ value: u.id, label: `${u.name} (${u.email})` }));
  if (owner && !owners.some((o) => o.value === owner))
    owners.unshift({ value: owner, label: owner });
  const tierHelp = TIERS.find((t) => t.value === tier)?.help;
  return (
    <Modal
      opened
      onClose={onClose}
      title={isNew ? "Add an AI use" : `Edit ${entry.name}`}
      centered
      size="lg"
    >
      <Stack>
        {isNew && (
          <TextInput
            label="Name"
            placeholder="e.g. Coding assistant, Support chatbot"
            value={name}
            onChange={(x) => setName(x.currentTarget.value)}
            required
          />
        )}
        <Textarea
          label="What is it for?"
          placeholder="e.g. Developers use AI in VS Code to write and review code"
          value={purpose}
          onChange={(x) => setPurpose(x.currentTarget.value)}
          autosize
          minRows={2}
          required
        />
        <SimpleGrid cols={{ base: 1, xs: 2 }}>
          <Select
            label="Owner"
            description="Who answers for this AI use"
            data={owners}
            value={owner}
            onChange={setOwner}
            searchable
          />
          <Select
            label="Cost centre"
            description="Where its AI spending is charged"
            placeholder="Choose, or type a new one"
            data={centreData}
            value={costCentre || null}
            onChange={(v) => setCostCentre(v ?? "")}
            searchable
            onSearchChange={setCentreSearch}
          />
        </SimpleGrid>
        <Select
          label="Risk level"
          description={tierHelp}
          data={TIERS.map(({ value, label }) => ({ value, label }))}
          value={tier}
          onChange={(v) => setTier(v ?? tier)}
          allowDeselect={false}
        />
        <MultiSelect
          label="Models it may use"
          description="Requests for any other model are refused."
          data={modelNames}
          value={models}
          onChange={setModels}
          placeholder={modelNames.length ? "Choose models" : "Add a model on Models & tools first"}
          searchable
          nothingFoundMessage="Add it on Models & tools first"
        />
        <AttributesInput
          value={attrs}
          onChange={setAttrs}
          description="Facts that attribute rules in your policy can test, one per line, e.g. its data classification. Changes are recorded as evidence."
          placeholder={"data_classification = confidential\nresidency = eu"}
        />
        <Switch
          label="Counts as high-risk under the EU AI Act (needs Critical or High)"
          checked={highRisk}
          onChange={(x) => setHighRisk(x.currentTarget.checked)}
        />
        {!isNew && (
          <Switch
            label="Active (turn off to retire it; its keys stop working)"
            checked={active}
            onChange={(x) => setActive(x.currentTarget.checked)}
          />
        )}
        {needsApproval && (
          <>
            <Alert color="yellow">
              This change makes the checks weaker (lower risk level or
              high-risk removed). Enter the approval reference, e.g.
              a ticket number.
            </Alert>
            <TextInput
              label="Approval reference"
              value={approval}
              onChange={(x) => setApproval(x.currentTarget.value)}
              required
            />
          </>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={(isNew && !name.trim()) || !purpose.trim() || !owner}
            onClick={async () => {
              const parsed = textToAttributes(attrs);
              if (parsed.error) {
                notifyError(new Error(parsed.error));
                return;
              }
              setBusy(true);
              const id = entry?.id ?? newId(name, taken);
              try {
                await api.put(`/register/${id}`, {
                  entry: {
                    ...(entry ?? {}),
                    id,
                    name: entry?.name ?? name.trim(),
                    purpose: purpose.trim(),
                    owner_id: owner,
                    cost_centre: costCentre.trim() || "general",
                    risk_tier: tier,
                    autonomy,
                    allowed_models: models,
                    allowed_tools: entry?.allowed_tools ?? [],
                    eu_ai_act_high_risk: highRisk,
                    active,
                    attributes: parsed.attributes,
                  },
                  approval_ref: approval.trim() || null,
                });
                notifyOk(
                  isNew
                    ? "AI use added. You can now create Captain keys for it."
                    : "Saved",
                );
                await qc.invalidateQueries({ queryKey: ["register"] });
                onClose();
              } catch (err) {
                if (err instanceof ApiError && err.code === "APPROVAL_REQUIRED")
                  setNeedsApproval(true);
                else notifyError(err);
              } finally {
                setBusy(false);
              }
            }}
          >
            {isNew ? "Add" : "Save"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
