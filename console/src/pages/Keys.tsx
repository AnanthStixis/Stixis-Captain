import {
  ActionIcon,
  Alert,
  Anchor,
  Box,
  Button,
  Code as MCode,
  Group,
  Menu,
  Modal,
  ScrollArea,
  SegmentedControl,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  Tooltip,
  VisuallyHidden,
} from "@mantine/core";
import { CopyButton } from "../components/CopyButton";
import {
  IconBan,
  IconCheck,
  IconCircleCheck,
  IconCircleDashed,
  IconClock,
  IconCopy,
  IconDots,
  IconKey,
  IconRefresh,
  IconSearch,
  IconUserX,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, type KeyView, type Me, type RegisterEntry, type UserView } from "../api";
import { can, useMe } from "../App";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
  ReasonModal,
} from "../components/common";
import { SetupSteps, useReadiness } from "../components/SetupSteps";
import { TeamInput } from "../components/TeamInput";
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
import { ago, day, TOOL_LABEL, TOOLS, when } from "../format";
import { C, TONES } from "../theme";

interface Issued {
  key: KeyView;
  raw_key: string;
  notice: string;
}

const WEEK = 7 * 86_400_000;
const expired = (k: KeyView) =>
  k.status === "ACTIVE" && !!k.expires_at && Date.parse(k.expires_at) <= Date.now();
const usable = (k: KeyView) => k.status === "ACTIVE" && !expired(k);
const soon = (k: KeyView) =>
  usable(k) && !!k.expires_at && Date.parse(k.expires_at) - Date.now() < WEEK;

type View = "all" | "active" | "soon" | "off";
const VIEWS: { value: View; label: string; test: (k: KeyView) => boolean }[] = [
  { value: "all", label: "All", test: () => true },
  { value: "active", label: "Active", test: usable },
  { value: "soon", label: "Expiring in 7 days", test: soon },
  { value: "off", label: "Revoked or expired", test: (k) => !usable(k) },
];

const toolOf = (k: KeyView) => {
  const t = k.application_id.split(".")[0] ?? "";
  return TOOL_LABEL[t] ?? t;
};

function KeyStatus({ k }: { k: KeyView }) {
  if (k.status === "REVOKED")
    return (
      <StatusBadge tone="crit" icon={IconBan} size="sm">
        Revoked
      </StatusBadge>
    );
  if (expired(k))
    return (
      <StatusBadge tone="neutral" icon={IconCircleDashed} size="sm">
        Expired
      </StatusBadge>
    );
  if (k.status !== "ACTIVE")
    return (
      <StatusBadge tone="neutral" size="sm">
        {k.status.toLowerCase()}
      </StatusBadge>
    );
  return (
    <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
      Active
    </StatusBadge>
  );
}

export function KeysPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["keys"],
    queryFn: () => api.get<KeyView[]>("/keys"),
  });
  const people = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
  });
  const nameOf = (id: string) =>
    id.startsWith("app:")
      ? id.slice(4)
      : (people.data?.find((u) => u.id === id)?.name ?? id);
  const [issueOpen, setIssueOpen] = useState(false);
  const [issued, setIssued] = useState<Issued | null>(null);
  const [revoke, setRevoke] = useState<KeyView | null>(null);
  const write = can(me, "keys:write");
  useNewFromAddress(() => setIssueOpen(true), write);
  const erase = can(me, "subjects:erase");
  const [eraseOpen, setEraseOpen] = useState(false);
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();

  const all = q.data ?? [];
  const test = VIEWS.find((v) => v.value === view)!.test;
  const rows = all.filter(
    (k) =>
      test(k) &&
      matches(
        search,
        k.key_id,
        k.label,
        k.principal_id,
        nameOf(k.principal_id),
        k.project_id,
        k.register_id,
        toolOf(k),
      ),
  );
  const filtered = !!search.trim() || view !== "all";

  const rotate = async (k: KeyView) => {
    try {
      setIssued(await api.post<Issued>(`/keys/${k.key_id}/rotate`));
      await qc.invalidateQueries({ queryKey: ["keys"] });
    } catch (e) {
      notifyError(e);
    }
  };

  return (
    <>
      <PageHeader
        title="Captain keys"
        description="A Captain key lets a person or an app use AI through Captain (instead of a provider's own key), so every use is checked and recorded. A key is shown once, when you create it; Captain keeps only a fingerprint."
        actions={
          <>
            {erase && (
              <Button
                variant="default"
                leftSection={<IconUserX size={16} color={TONES.crit.text} />}
                onClick={() => setEraseOpen(true)}
              >
                Erase a person
              </Button>
            )}
            {write && (
              <Button
                leftSection={<IconKey size={16} />}
                onClick={() => setIssueOpen(true)}
              >
                Create a key
              </Button>
            )}
          </>
        }
      />
      <EraseModal
        opened={eraseOpen}
        onClose={() => setEraseOpen(false)}
        keys={all}
      />
      <Section
        flush
        title="Keys"
        description={
          q.data
            ? `${all.length.toLocaleString()} ${all.length === 1 ? "key" : "keys"}, ${all.filter(usable).length.toLocaleString()} active`
            : undefined
        }
        actions={
          <SearchBox
            label="Search keys"
            placeholder="Search key, person, team or tool"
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
                title="No keys yet"
                icon={IconKey}
                action={
                  write && (
                    <Button
                      leftSection={<IconKey size={16} />}
                      onClick={() => setIssueOpen(true)}
                    >
                      Create a key
                    </Button>
                  )
                }
              >
                Give each person or app its own key, so every AI call is checked
                and counted for them.
              </EmptyState>
            ) : rows.length === 0 ? (
              <EmptyState
                title="No keys match"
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
                Try another key, person, team or tool.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={980}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Key</Table.Th>
                      <Table.Th>Who</Table.Th>
                      <Table.Th>AI use</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Last used</Table.Th>
                      <Table.Th>Expires</Table.Th>
                      <Table.Th w={56}>
                        <VisuallyHidden>Actions</VisuallyHidden>
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((k) => (
                      <Table.Tr key={k.key_id}>
                        <Table.Td>
                          <Code>{k.key_id}</Code>
                          {k.label && (
                            <Text fz={12} c="dimmed" mt={2}>
                              {k.label}
                            </Text>
                          )}
                          {k.channel && (
                            <StatusBadge
                              tone={k.content_checks === "not_checked" ? "warn" : "neutral"}
                              size="sm"
                            >
                              {k.content_checks === "not_checked"
                                ? `Registered for ${k.channel}: content not checked`
                                : `Registered for ${k.channel}: content still checked`}
                            </StatusBadge>
                          )}
                        </Table.Td>
                        <Table.Td maw={280}>
                          <Who
                            name={nameOf(k.principal_id)}
                            app={k.principal_id.startsWith("app:")}
                            sub={[k.project_id && `${k.project_id} team`, toolOf(k)]
                              .filter(Boolean)
                              .join(" · ")}
                          />
                        </Table.Td>
                        <Table.Td>
                          <Code>{k.register_id}</Code>
                        </Table.Td>
                        <Table.Td>
                          <KeyStatus k={k} />
                          {k.revoked_reason && (
                            <Text fz={12} c="dimmed" mt={4} maw={220}>
                              {k.revoked_reason}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {k.last_used_at ? (
                            <Tooltip label={when(k.last_used_at)}>
                              <Text span size="sm" c={C.secondary}>
                                {ago(k.last_used_at)}
                              </Text>
                            </Tooltip>
                          ) : (
                            <Text span size="sm" c="dimmed">
                              Never used
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {!k.expires_at ? (
                            <Text span size="sm" c="dimmed">
                              Never
                            </Text>
                          ) : soon(k) ? (
                            <StatusBadge tone="warn" icon={IconClock} size="sm">
                              {day(k.expires_at)}
                            </StatusBadge>
                          ) : (
                            <Text span size="sm" c={C.secondary}>
                              {day(k.expires_at)}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {write && k.status === "ACTIVE" && (
                            <Menu position="bottom-end" width={190}>
                              <Menu.Target>
                                <ActionIcon
                                  variant="subtle"
                                  color="gray"
                                  aria-label={`Actions for key ${k.key_id}`}
                                >
                                  <IconDots size={18} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                <Menu.Item
                                  leftSection={<IconRefresh size={16} />}
                                  onClick={() => void rotate(k)}
                                >
                                  Replace with a new key
                                </Menu.Item>
                                <Menu.Divider />
                                <Menu.Item
                                  color="red"
                                  leftSection={<IconBan size={16} />}
                                  onClick={() => setRevoke(k)}
                                >
                                  Revoke
                                </Menu.Item>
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

      <IssueModal
        opened={issueOpen}
        onClose={() => setIssueOpen(false)}
        onIssued={async (i) => {
          setIssueOpen(false);
          setIssued(i);
          await qc.invalidateQueries({ queryKey: ["keys"] });
          await qc.invalidateQueries({ queryKey: ["teams"] });
        }}
      />
      <Modal
        opened={!!issued}
        onClose={() => setIssued(null)}
        title="Copy the new key now"
        centered
        size="lg"
        closeOnClickOutside={false}
      >
        {issued && (
          <Stack>
            <Alert color="yellow">{issued.notice}</Alert>
            <MCode block style={{ wordBreak: "break-all", fontSize: 13 }}>
              {issued.raw_key}
            </MCode>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setIssued(null)}>
                I have stored it
              </Button>
              <CopyButton value={issued.raw_key}>
                {({ copied, copy }) => (
                  <Button
                    onClick={copy}
                    color={copied ? "teal" : undefined}
                    leftSection={copied ? <IconCheck size={16} /> : <IconCopy size={16} />}
                  >
                    {copied ? "Copied" : "Copy key"}
                  </Button>
                )}
              </CopyButton>
            </Group>
          </Stack>
        )}
      </Modal>
      <ReasonModal
        opened={!!revoke}
        onClose={() => setRevoke(null)}
        title="Revoke key"
        danger
        confirmLabel="Revoke now"
        description={
          <>
            Key <Code>{revoke?.key_id}</Code> stops working on every Captain
            instance within seconds. This cannot be undone.
          </>
        }
        onConfirm={async (reason) => {
          await api.post(`/keys/${revoke!.key_id}/revoke`, { reason });
          notifyOk("Key revoked");
          await qc.invalidateQueries({ queryKey: ["keys"] });
        }}
      />
    </>
  );
}

function IssueModal({
  opened,
  onClose,
  onIssued,
}: {
  opened: boolean;
  onClose: () => void;
  onIssued: (i: Issued) => Promise<void>;
}) {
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
  const readiness = useReadiness();
  const [forWhom, setForWhom] = useState<"person" | "app">("person");
  const [person, setPerson] = useState<string | null>(null);
  const [appName, setAppName] = useState("");
  const [use, setUse] = useState<string | null>(null);
  const [tool, setTool] = useState<string | null>("vscode");
  const [team, setTeam] = useState("");
  const stage = "DEVELOPMENT";
  const [expiry, setExpiry] = useState<string | null>("90");
  const [note, setNote] = useState("");
  const [checks, setChecks] = useState<string | null>("");
  const [approvalRef, setApprovalRef] = useState("");
  const [more, setMore] = useState(false);
  const [busy, setBusy] = useState(false);
  const uses = (reg.data ?? []).filter((r) => r.active);
  const chosenUse = use ?? (uses.length === 1 ? (uses[0]?.id ?? null) : null);
  const chosen = users.data?.find((u) => u.id === person);
  const me = useQuery({
    queryKey: ["me-key-options"],
    queryFn: () => api.get<Me>("/me"),
    enabled: opened,
  });
  // Offered for any key, person or app: the registration is about the key, not who holds
  // it. Only when the administrator has switched the feature on (it is off by default).
  const canSkipChecks = !!me.data?.inspection_exempt_keys;
  const skipChecks = canSkipChecks && !!checks;
  const ready =
    (forWhom === "person" ? !!person : appName.trim().length >= 2) &&
    !!chosenUse &&
    !!tool &&
    (!skipChecks || approvalRef.trim().length >= 3);
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      title="Create a Captain key"
      centered
      size="lg"
    >
      {readiness.data && !readiness.data.ready_for_keys ? (
        <Stack>
          <Text size="sm">
            Before the first key, finish these steps. Each opens right here;
            they tick themselves when done.
          </Text>
          <SetupSteps upTo="budget" />
        </Stack>
      ) : (
        <Stack>
          <SegmentedControl
            data={[
              { value: "person", label: "For a person" },
              { value: "app", label: "For an app or service" },
            ]}
            value={forWhom}
            onChange={(v) => setForWhom(v as "person" | "app")}
          />
          {forWhom === "person" ? (
            <Select
              label="Who will use it?"
              description="People are added on the Users page"
              placeholder="Search by name or email"
              data={(users.data ?? [])
                .filter((u) => u.active)
                .map((u) => ({
                  value: u.id,
                  label: `${u.name} (${u.email})${u.job_title ? ` · ${u.job_title}` : ""}`,
                }))}
              value={person}
              onChange={(v) => {
                setPerson(v);
                const u = users.data?.find((x) => x.id === v);
                setTeam(u?.team ?? "");
              }}
              searchable
              nothingFoundMessage="No such user: add them on the Users page first"
            />
          ) : (
            <TextInput
              label="App or service name"
              description="For example: Support chatbot, Invoice reader"
              value={appName}
              onChange={(e) => setAppName(e.currentTarget.value)}
            />
          )}
          <SimpleGrid cols={{ base: 1, xs: 2 }}>
            <TeamInput
              label="Team"
              description={
                forWhom === "person"
                  ? "Filled in from the person's team; costs are grouped by it"
                  : "The team that owns this app; costs are grouped by it"
              }
              value={team}
              onChange={setTeam}
            />
            <Select
              label="Which tool will use it?"
              data={TOOLS}
              value={tool}
              onChange={setTool}
              allowDeselect={false}
            />
          </SimpleGrid>
          {reg.data && uses.length === 0 ? (
            <Alert color="yellow">
              First describe at least one approved AI use on the{" "}
              <b>AI Register</b> page (for example "Coding assistant"). Every
              key belongs to one, so Captain knows which rules apply.
            </Alert>
          ) : (uses.length > 1 || more) && (
            <Select
              label="What is it for?"
              description="The approved AI use from the AI Register; its rules (models, data, budget) apply to this key"
              data={uses.map((r) => ({
                value: r.id,
                label: r.purpose ? `${r.name}: ${r.purpose}` : r.name,
              }))}
              value={chosenUse}
              onChange={setUse}
              searchable
            />
          )}
          <Anchor component="button" size="sm" onClick={() => setMore(!more)} ta="left">
            {more ? "Fewer options" : "More options (AI use, expiry, note)"}
          </Anchor>
          {more && (
          <SimpleGrid cols={{ base: 1, xs: 2 }}>
            <Select
              label="Stops working after"
              data={[
                { value: "30", label: "30 days" },
                { value: "90", label: "90 days (recommended)" },
                { value: "180", label: "180 days" },
                { value: "365", label: "1 year" },
                { value: "", label: "Never (not recommended)" },
              ]}
              value={expiry}
              onChange={setExpiry}
              allowDeselect={false}
            />
            <TextInput
              label="Note (optional)"
              placeholder="e.g. Ravi's laptop"
              value={note}
              onChange={(e) => setNote(e.currentTarget.value)}
            />
            {canSkipChecks && (
              <Select
                label="Content checks"
                description="Normal keys have their prompts and replies checked"
                data={[
                  { value: "", label: "Normal (recommended)" },
                  { value: "API", label: "Register for a direct API application" },
                  { value: "SDK", label: "Register for an application using the SDK" },
                ]}
                value={checks}
                onChange={setChecks}
                allowDeselect={false}
              />
            )}
            {skipChecks && (
              <TextInput
                label="Approval reference"
                description="The change or approval record. It is saved with the key."
                value={approvalRef}
                onChange={(e) => setApprovalRef(e.currentTarget.value)}
              />
            )}
            {skipChecks && (
              <Alert color="yellow" style={{ gridColumn: "1 / -1" }}>
                Captain records that this key is registered for an application.
                It cannot tell which program actually uses the key, so give it
                only to that application. Usage, budgets and limits still apply.
              </Alert>
            )}
          </SimpleGrid>
          )}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button
              loading={busy}
              disabled={!ready}
              onClick={async () => {
                setBusy(true);
                try {
                  await onIssued(
                    await api.post<Issued>("/keys", {
                      principal_id: forWhom === "person" ? person : "",
                      app_name: forWhom === "app" ? appName.trim() : null,
                      register_id: chosenUse,
                      project_id: team.trim() || chosen?.team || "general",
                      application_id: tool,
                      environment: stage,
                      ttl_days: expiry ? Number(expiry) : null,
                      label: note.trim(),
                      ...(skipChecks
                        ? { channel: checks, approval_ref: approvalRef.trim() }
                        : {}),
                    }),
                  );
                } catch (e) {
                  notifyError(e);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Create key
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

/** Erasure (ADR-005): deletes the person's key so their evidence can never be linked to
 * them again. Typing the id a second time guards against erasing the wrong person. */
function EraseModal({
  opened,
  onClose,
  keys,
}: {
  opened: boolean;
  onClose: () => void;
  keys: KeyView[];
}) {
  const [id, setId] = useState("");
  const [again, setAgain] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const live = keys.filter(
    (k) => k.principal_id === id.trim() && k.status === "ACTIVE",
  );
  const close = () => {
    setId("");
    setAgain("");
    setReason("");
    onClose();
  };
  const ready =
    id.trim() !== "" &&
    again.trim() === id.trim() &&
    reason.trim().length >= 3 &&
    live.length === 0;
  return (
    <Modal
      opened={opened}
      onClose={close}
      title="Erase a person"
      centered
      size="lg"
    >
      <Stack>
        <Alert color="red" title="This cannot be undone">
          The person's events and records stay, and stay in every total, but
          from now on they are shown as "erased subject" and can never be linked
          to this person again. Their console sign-in stops working. Backups
          taken before now still hold the link until they expire (at most 30
          days).
        </Alert>
        <TextInput
          label="Person (principal id)"
          value={id}
          onChange={(e) => setId(e.currentTarget.value)}
          data-autofocus
          required
        />
        {live.length > 0 && (
          <Alert color="yellow">
            This person still has {live.length} active key
            {live.length > 1 ? "s" : ""} ({live.map((k) => k.key_id).join(", ")}
            ). Revoke {live.length > 1 ? "them" : "it"} first, so no new
            evidence is written for them.
          </Alert>
        )}
        <TextInput
          label="Type the id again to confirm"
          value={again}
          onChange={(e) => setAgain(e.currentTarget.value)}
          required
        />
        <TextInput
          label="Reason (recorded in the evidence ledger)"
          description="Use a ticket number. Do not write the person's name here: the reason is kept for good."
          value={reason}
          onChange={(e) => setReason(e.currentTarget.value)}
          required
        />
        <Text size="xs" c="dimmed">
          Their principal record, keys, approval tickets, alerts, budgets, rate
          limits and kill switches are changed to the same "erased subject" at
          the same time.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={close}>
            Cancel
          </Button>
          <Button
            color="red"
            loading={busy}
            disabled={!ready}
            onClick={async () => {
              setBusy(true);
              try {
                const r = await api.post<{ status: string }>(
                  `/subjects/${encodeURIComponent(id.trim())}/erase`,
                  { reason: reason.trim() },
                );
                notifyOk(
                  r.status === "erased"
                    ? `${id.trim()} erased. Their events now show as "erased subject".`
                    : "Nothing to erase: no evidence links to this id.",
                );
                close();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Erase permanently
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
