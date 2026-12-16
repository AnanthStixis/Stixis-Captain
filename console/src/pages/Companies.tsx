import { ActionIcon, Alert, Anchor, Box, Button, Code, Collapse, Drawer, Group, Modal, ScrollArea, Select, Stack, Switch, Table, Text, TextInput, Tooltip, UnstyledButton, VisuallyHidden } from "@mantine/core";
import {
  IconBuilding,
  IconChevronDown,
  IconChevronRight,
  IconCircleCheck,
  IconCircleDashed,
  IconDownload,
  IconEye,
  IconPencil,
  IconPlus,
  IconRefresh,
  IconRocket,
  IconSearch,
  IconTrash,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState } from "react";

import { api, download } from "../api";
import { can, useMe } from "../App";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
} from "../components/common";
import { CopyButton } from "../components/CopyButton";
import { ago, when } from "../format";
import { EmptyState, matches, Pager, SearchBox, Section, StatusBadge, useUrlSearch } from "../components/ui";
import { C, type Tone } from "../theme";
import { CompanyFields, type CompanyForm, detailsOf, EMPTY_FORM, formReady, splitList } from "./companyFields";

interface Summary {
  company_name: string;
  adopters: string[];
  checklist_done: number;
  users: number;
  org_admins: number;
  active_keys: number;
  calls_last_7_days: number;
}

interface Company {
  code: string;
  details: {
    company_name: string;
    legal_name: string;
    domains: string[];
    country: string;
    industry: string;
  };
  status: "onboarding" | "active" | "suspended";
  region: string;
  environment: "pilot" | "prod";
  org_admin_email: string;
  org_admin_name: string;
  admin_url: string | null;
  created_at: string;
  bootstrapped_at: string | null;
  last_summary: Summary | null;
  last_checked: string | null;
  last_error: string | null;
  shared?: boolean; // one shared Captain: storage is created on Add, no install files
  provisioned?: boolean;
  deleted_at?: string;
  destroyed_at?: string;
  destroy_started?: boolean; // a destroy that did not finish: no restore
  archive?: string; // evidence archive file kept on the server after destroy
}

const STATUS: Record<Company["status"], { label: string; tone: Tone }> = {
  onboarding: { label: "Onboarding", tone: "info" },
  active: { label: "Active", tone: "good" },
  suspended: { label: "Inactive", tone: "neutral" },
};
const STATUSES = ["active", "onboarding", "suspended"] as const;
const PAGE_SIZES = ["10", "25", "50"];

function CompanyStatus({ status }: { status: Company["status"] }) {
  return (
    <StatusBadge
      tone={STATUS[status]?.tone ?? "neutral"}
      icon={status === "suspended" ? IconCircleDashed : status === "active" ? IconCircleCheck : null}
      size="sm"
    >
      {STATUS[status]?.label ?? status}
    </StatusBadge>
  );
}

/** "1 user", "3 users". */
const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

type View = "all" | Company["status"];

/** An icon button with its name as tooltip and label. */
function RowAction({ label, color = "gray", onClick, children }: { label: string; color?: string; onClick: () => void; children: ReactNode }) {
  return (
    <Tooltip label={label}>
      <ActionIcon variant="subtle" color={color} aria-label={label} onClick={onClick}>
        {children}
      </ActionIcon>
    </Tooltip>
  );
}

export function CompaniesPage() {
  const qc = useQueryClient();
  const write = can(useMe().data, "companies:write"); // a Visitor only looks
  const q = useQuery({
    queryKey: ["companies"],
    queryFn: () => api.get<Company[]>("/companies"),
  });
  const [adding, setAdding] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Company | null>(null);
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [switching, setSwitching] = useState<string | null>(null);
  const removed = useQuery({
    queryKey: ["companies", "deleted"],
    queryFn: () => api.get<Company[]>("/companies?deleted=true"),
  });
  const [destroying, setDestroying] = useState<Company | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["companies"] });
  // Newest first.
  const all = [...(q.data ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const rows = all.filter(
    (c) =>
      (view === "all" || c.status === view) &&
      matches(search, c.details.company_name, c.code, c.org_admin_email),
  );
  useEffect(() => setPage(1), [search, view, pageSize]);
  // A delete can leave the last page empty.
  const current = Math.min(page, Math.max(1, Math.ceil(rows.length / pageSize)));
  const first = (current - 1) * pageSize;
  const filtered = !!search.trim() || view !== "all";
  const setActive = async (c: Company, active: boolean) => {
    setSwitching(c.code);
    try {
      await api.put(`/companies/${c.code}`, { status: active ? "active" : "suspended" });
      await refresh();
    } catch (e) {
      notifyError(e);
    } finally {
      setSwitching(null);
    }
  };
  const byCode = (code: string | null) => q.data?.find((c) => c.code === code) ?? null;
  const shown = byCode(viewing);
  const edited = byCode(editing);
  return (
    <>
      <PageHeader
        title="Companies"
        description="Stixis only: the companies using Captain. Each company has its own separate Captain; this list holds its details, where its Captain is, and a health check. No company's AI activity or evidence comes here."
        actions={
          write && (
            <Button
              leftSection={<IconPlus size={16} />}
              onClick={() => setAdding(true)}
            >
              Add a company
            </Button>
          )
        }
      />
      <Section
        flush
        title="All companies"
        description={
          q.data
            ? `${count(all.length, "company", "companies")}, ${all.filter((c) => c.status === "active").length.toLocaleString()} active. Newest first.`
            : undefined
        }
        actions={
          <>
            <Select
              aria-label="Status"
              w={180}
              allowDeselect={false}
              value={view}
              onChange={(v) => setView((v ?? "all") as View)}
              data={[
                { value: "all", label: "All statuses" },
                ...STATUSES.map((s) => ({ value: s, label: STATUS[s].label })),
              ]}
            />
            <SearchBox label="Search companies" placeholder="Search name, code or org admin" value={search} onChange={setSearch} />
          </>
        }
      >
        <QueryState isLoading={q.isLoading} error={q.error}>
          {all.length === 0 ? (
            <EmptyState
              title="No companies yet"
              icon={IconBuilding}
              action={
                write && (
                  <Button leftSection={<IconPlus size={16} />} onClick={() => setAdding(true)}>
                    Add a company
                  </Button>
                )
              }
            >
              {write ? "Add the first company that will use Captain." : "No company has been added yet."}
            </EmptyState>
          ) : rows.length === 0 ? (
            <EmptyState
              title="No companies match"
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
              Try a company name, its code or the org admin's email address, or another status.
            </EmptyState>
          ) : (
            <>
              <ScrollArea>
                <Table highlightOnHover miw={860}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th w={64}>S.No</Table.Th>
                      <Table.Th>Company</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th>Active</Table.Th>
                      <Table.Th>Org admin</Table.Th>
                      <Table.Th ta="right">Uses, 7 days</Table.Th>
                      <Table.Th ta="right">Actions</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.slice(first, first + pageSize).map((c, i) => (
                      <Table.Tr key={c.code}>
                        <Table.Td className="tnum" c="dimmed">
                          {first + i + 1}
                        </Table.Td>
                        <Table.Td maw={280}>
                          <Text size="sm" fw={500} c={C.heading} truncate>
                            {c.details.company_name}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <CompanyStatus status={c.status} />
                        </Table.Td>
                        <Table.Td>
                          <Switch
                            aria-label={`Active: ${c.details.company_name}`}
                            checked={c.status === "active"}
                            disabled={!write || switching === c.code}
                            onChange={(e) => setActive(c, e.currentTarget.checked)}
                          />
                        </Table.Td>
                        <Table.Td c={C.secondary}>{c.org_admin_email}</Table.Td>
                        <Table.Td ta="right">
                          {c.last_summary ? (
                            c.last_summary.calls_last_7_days.toLocaleString()
                          ) : (
                            <Box component="span" c="dimmed">
                              —
                            </Box>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Group gap={4} justify="flex-end" wrap="nowrap">
                            <RowAction label={`View ${c.details.company_name}`} onClick={() => setViewing(c.code)}>
                              <IconEye size={16} />
                            </RowAction>
                            {write && (
                              <>
                                <RowAction label={`Edit ${c.details.company_name}`} onClick={() => setEditing(c.code)}>
                                  <IconPencil size={16} />
                                </RowAction>
                                <RowAction label={`Delete ${c.details.company_name}`} color="red" onClick={() => setDeleting(c)}>
                                  <IconTrash size={16} />
                                </RowAction>
                              </>
                            )}
                          </Group>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </ScrollArea>
              <Group px={20} py={12} gap="md" wrap="wrap" style={{ borderTop: `1px solid ${C.lineSoft}` }}>
                <Group gap={8} wrap="nowrap">
                  <Text size="sm" c="dimmed">
                    Rows per page
                  </Text>
                  <Select
                    aria-label="Rows per page"
                    size="xs"
                    w={80}
                    allowDeselect={false}
                    data={PAGE_SIZES}
                    value={String(pageSize)}
                    onChange={(v) => setPageSize(Number(v ?? 10))}
                  />
                </Group>
                <Box style={{ flex: "1 1 240px" }}>
                  <Pager page={current} pageSize={pageSize} total={rows.length} onChange={setPage} />
                </Box>
              </Group>
            </>
          )}
        </QueryState>
      </Section>
      {!!removed.data?.length && <DeletedCompanies rows={removed.data} write={write} onDestroy={setDestroying} onRestored={refresh} />}
      {destroying && (
        <DestroyData
          company={destroying}
          onClose={() => setDestroying(null)}
          onDestroyed={async () => {
            setDestroying(null);
            await refresh();
          }}
        />
      )}
      {adding && (
        <AddCompany
          onClose={() => setAdding(false)}
          onAdded={async (code) => {
            setAdding(false);
            await refresh();
            setEditing(code); // next step: generate its URL
          }}
        />
      )}
      {shown && <ViewCompany company={shown} onClose={() => setViewing(null)} onChanged={refresh} />}
      {edited && (
        <EditCompany
          key={edited.code}
          company={edited}
          onClose={() => setEditing(null)}
          onChanged={refresh}
          onDelete={setDeleting}
        />
      )}
      {deleting && (
        <DeleteCompany
          company={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={async () => {
            setDeleting(null);
            setEditing(null);
            await refresh();
          }}
        />
      )}
    </>
  );
}

function AddCompany({
  onClose,
  onAdded,
}: {
  onClose: () => void;
  onAdded: (code: string) => Promise<void>;
}) {
  const [f, setF] = useState<CompanyForm>(EMPTY_FORM);
  const [busy, setBusy] = useState(false);
  return (
    <Modal opened onClose={onClose} title="Add a company" centered size="lg">
      <Stack>
        <CompanyFields value={f} onChange={setF} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!formReady(f)}
            loading={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const added = await api.post<Company>("/companies", {
                  details: detailsOf(f),
                  org_admin_email: f.org_admin_email.trim(),
                  org_admin_name: f.org_admin_name.trim(),
                });
                notifyOk("Company added");
                await onAdded(added.code);
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            Add company
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function DeletedCompanies({
  rows,
  write,
  onDestroy,
  onRestored,
}: {
  rows: Company[];
  write: boolean;
  onDestroy: (c: Company) => void;
  onRestored: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [restoring, setRestoring] = useState<string | null>(null);
  const restore = async (code: string) => {
    setRestoring(code);
    try {
      await api.post(`/companies/${code}/restore`);
      notifyOk("Company restored as Inactive. Switch it to Active when it is ready.");
      await onRestored();
    } catch (e) {
      notifyError(e);
    } finally {
      setRestoring(null);
    }
  };
  const latest = [...rows].sort((a, b) => (b.deleted_at ?? "").localeCompare(a.deleted_at ?? ""));
  return (
    <Box mt="lg">
      <Section flush>
        <UnstyledButton w="100%" px={20} py={16} aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <Group gap={8} wrap="nowrap">
            {open ? <IconChevronDown size={18} aria-hidden /> : <IconChevronRight size={18} aria-hidden />}
            <Text fw={600} fz={16} c={C.heading}>
              Deleted companies ({rows.length.toLocaleString()})
            </Text>
          </Group>
        </UnstyledButton>
        <Collapse in={open}>
          <Box style={{ borderTop: `1px solid ${C.lineSoft}` }}>
            <Text size="sm" c="dimmed" px={20} py={10}>
              Data is kept, and a company can be restored, until you destroy its data.
            </Text>
            <ScrollArea>
              <Table miw={680}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Company</Table.Th>
                    <Table.Th>Deleted on</Table.Th>
                    <Table.Th><VisuallyHidden>Actions</VisuallyHidden></Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {latest.map((c) => (
                    <Table.Tr key={c.code}>
                      <Table.Td maw={280}>
                        <Text size="sm" fw={500} c={C.heading} truncate>
                          {c.details.company_name}
                        </Text>
                        <Text fz={12} c="dimmed">
                          {c.code}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        {c.deleted_at ? (
                          <>
                            <Text size="sm">{when(c.deleted_at)}</Text>
                            <Text fz={12} c="dimmed">
                              {ago(c.deleted_at)}
                            </Text>
                          </>
                        ) : (
                          "—"
                        )}
                      </Table.Td>
                      <Table.Td ta="right">
                        {c.destroyed_at ? (
                          <Text size="sm" c="dimmed">
                            Data destroyed {ago(c.destroyed_at)} · evidence archive <Code>{c.archive}</Code>
                          </Text>
                        ) : (
                          <Group gap="xs" justify="flex-end" wrap="nowrap">
                            {!c.shared && (
                              <Text size="sm" c="dimmed">
                                Its data is in its own install
                              </Text>
                            )}
                            {write && !c.destroy_started && (
                              <Button size="xs" variant="default" loading={restoring === c.code} onClick={() => restore(c.code)}>
                                Restore
                              </Button>
                            )}
                            {write && c.shared && (
                              <Button size="xs" color="red" variant="subtle" onClick={() => onDestroy(c)}>
                                Destroy data
                              </Button>
                            )}
                          </Group>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          </Box>
        </Collapse>
      </Section>
    </Box>
  );
}

/** A red action that is enabled only once the company's name has been typed. */
function ConfirmByName({
  title,
  name,
  action,
  children,
  onClose,
  onConfirm,
}: {
  title: string;
  name: string;
  action: string;
  children: ReactNode;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Modal opened onClose={onClose} title={title} centered>
      <Stack>
        {children}
        <TextInput
          label={`Type ${name} to confirm`}
          value={typed}
          onChange={(e) => setTyped(e.currentTarget.value)}
          data-autofocus
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            color="red"
            loading={busy}
            disabled={typed.trim() !== name}
            onClick={async () => {
              setBusy(true);
              try {
                await onConfirm();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            {action}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Removes a company from Captain. Nothing is destroyed. */
function DeleteCompany({
  company: c,
  onClose,
  onDeleted,
}: {
  company: Company;
  onClose: () => void;
  onDeleted: () => Promise<void>;
}) {
  const name = c.details.company_name.trim();
  return (
    <ConfirmByName
      title={`Delete ${name}`}
      name={name}
      action="Delete company"
      onClose={onClose}
      onConfirm={async () => {
        await api.post(`/companies/${c.code}/delete`, { confirm_name: name });
        notifyOk("Company deleted");
        await onDeleted();
      }}
    >
      <Text size="sm">
        {c.shared
          ? "The company is removed from this list and its Captain stops working: nobody there can sign in or use AI through it. Its data and evidence are kept, not destroyed."
          : "The company is removed from this list only. Its own Captain is not touched and keeps running until it is removed where it is installed."}
      </Text>
      <Text size="sm">
        You can restore it later from the list of deleted companies. The code <Code>{c.code}</Code> cannot be used by
        another company.
      </Text>
    </ConfirmByName>
  );
}

/** The second step, for a deleted company on a shared Captain. Irreversible. */
function DestroyData({
  company: c,
  onClose,
  onDestroyed,
}: {
  company: Company;
  onClose: () => void;
  onDestroyed: () => Promise<void>;
}) {
  const name = c.details.company_name.trim();
  return (
    <ConfirmByName
      title={`Destroy data of ${name}`}
      name={name}
      action="Destroy data"
      onClose={onClose}
      onConfirm={async () => {
        await api.post(`/companies/${c.code}/destroy`, { confirm_name: name });
        notifyOk("Company data destroyed");
        await onDestroyed();
      }}
    >
      <Text size="sm">
        This permanently removes the company's users, keys, settings, evidence ledger and signing key.{" "}
        <b>It cannot be undone.</b>
      </Text>
      <Text size="sm">
        An archive of the evidence ledger and its public key is saved on the server first. Database backups made earlier
        still hold the company's data until they expire.
      </Text>
    </ConfirmByName>
  );
}

/** Runs one action at a time, reloading the companies after it. */
function useActions(onChanged: () => Promise<void>) {
  const [busy, setBusy] = useState<string | null>(null);
  const run = async (what: string, fn: () => Promise<void>) => {
    setBusy(what);
    try {
      await fn();
      await onChanged();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(null);
    }
  };
  return { busy, run };
}

/** The company's Captain address, or why there is none yet. */
function CaptainUrl({ company: c }: { company: Company }) {
  if (c.shared && !c.provisioned)
    return (
      <Text size="sm" c="dimmed">
        Not created yet
      </Text>
    );
  if (!c.admin_url)
    return (
      <Text size="sm" c="dimmed">
        Not set yet
      </Text>
    );
  return (
    <Group gap="xs" wrap="wrap">
      <Anchor href={c.admin_url} target="_blank" rel="noreferrer" size="sm" style={{ wordBreak: "break-all" }}>
        {c.admin_url}
      </Anchor>
      <CopyButton value={c.admin_url}>
        {({ copied, copy }) => (
          <Button size="compact-xs" variant="default" onClick={copy}>
            {copied ? "Copied" : "Copy"}
          </Button>
        )}
      </CopyButton>
    </Group>
  );
}

function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Box>
      <Text className="cp-overline">{label}</Text>
      <Box mt={2} fz="sm">
        {children || "—"}
      </Box>
    </Box>
  );
}

/** The company's details, read only, with a fresh status check. */
function ViewCompany({
  company: c,
  onClose,
  onChanged,
}: {
  company: Company;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const { busy, run } = useActions(onChanged);
  const write = can(useMe().data, "companies:write");
  const s = c.last_summary;
  return (
    <Drawer opened onClose={onClose} title={c.details.company_name} position="right" size="lg">
      <Stack gap="md">
        <Box>
          <CompanyStatus status={c.status} />
        </Box>
        <Detail label="Company captain URL">
          <CaptainUrl company={c} />
        </Detail>
        <Detail label="Company code">{c.code}</Detail>
        <Detail label="Email">{c.details.domains.join(", ")}</Detail>
        <Detail label="Country">{c.details.country}</Detail>
        <Detail label="Industry">{c.details.industry}</Detail>
        <Detail label="Org admin">
          {c.org_admin_name ? `${c.org_admin_name} · ${c.org_admin_email}` : c.org_admin_email}
        </Detail>
        <Detail label="Added">{when(c.created_at)}</Detail>
        <Box pt="md" style={{ borderTop: `1px solid ${C.lineSoft}` }}>
          <Text className="cp-overline" mb={6}>
            Health
          </Text>
          {c.last_error && (
            <Alert color="red" mb="xs">
              {c.last_error}
            </Alert>
          )}
          {s && (
            <Text size="sm">
              {count(s.users, "user")} ({count(s.org_admins, "org admin")}) · {count(s.active_keys, "Captain key")} ·{" "}
              {count(s.calls_last_7_days, "use")} in 7 days
              {!c.shared && ` · tools: ${s.adopters.join(", ") || "none chosen"}`}
            </Text>
          )}
          <Text size="sm" c="dimmed">
            {c.last_checked ? `Checked ${ago(c.last_checked)}` : "Not checked yet"}
          </Text>
          {write && (
          <Button
            size="xs"
            mt={8}
            variant="default"
            leftSection={<IconRefresh size={14} />}
            disabled={c.shared ? !c.provisioned : !c.admin_url}
            loading={busy === "check"}
            onClick={() =>
              run("check", async () => {
                await api.post(`/companies/${c.code}/refresh`);
              })
            }
          >
            Refresh status
          </Button>
          )}
        </Box>
      </Stack>
    </Drawer>
  );
}

/** Everything that changes a company: its details, its Captain, its status, deleting it. */
function EditCompany({
  company: c,
  onClose,
  onChanged,
  onDelete,
}: {
  company: Company;
  onClose: () => void;
  onChanged: () => Promise<void>;
  onDelete: (c: Company) => void;
}) {
  const [f, setF] = useState<CompanyForm>({
    company_name: c.details.company_name,
    email: c.details.domains.join(", "),
    country: c.details.country,
    industries: splitList(c.details.industry),
    org_admin_email: c.org_admin_email,
    org_admin_name: c.org_admin_name,
  });
  const [url, setUrl] = useState("");
  const [invite, setInvite] = useState<{
    invite_url: string | null;
    message: string;
  } | null>(null);
  const { busy, run } = useActions(onChanged);
  const divider = { borderTop: `1px solid ${C.lineSoft}` };
  return (
    <Drawer opened onClose={onClose} title={`Edit ${c.details.company_name}`} position="right" size="lg">
      <Stack gap="lg">
        <Stack>
          <CompanyFields value={f} onChange={setF} />
          <Group justify="flex-end">
            <Button
              disabled={!formReady(f)}
              loading={busy === "save"}
              onClick={() =>
                run("save", async () => {
                  await api.put(`/companies/${c.code}`, {
                    details: { ...c.details, ...detailsOf(f) },
                    org_admin_email: f.org_admin_email.trim(),
                    org_admin_name: f.org_admin_name.trim(),
                  });
                  notifyOk("Changes saved");
                })
              }
            >
              Save changes
            </Button>
          </Group>
        </Stack>

        <Stack gap="xs" pt="md" style={divider}>
          <Text className="cp-overline">Company captain URL</Text>
          <CaptainUrl company={c} />
          {c.shared && !c.provisioned && (
            <>
              {c.last_error && <Alert color="red">{c.last_error}</Alert>}
              <Box>
                <Button
                  size="xs"
                  variant="default"
                  loading={busy === "prov"}
                  onClick={() =>
                    run("prov", async () => {
                      await api.post(`/companies/${c.code}/provision`);
                    })
                  }
                >
                  Create it now
                </Button>
              </Box>
            </>
          )}
          {!c.shared && (
            <>
              <Text size="sm" c="dimmed">
                This company has its own install: download its install files, then save the address it answers at.
              </Text>
              <Box>
                <Button
                  size="xs"
                  variant="default"
                  leftSection={<IconDownload size={14} />}
                  onClick={() =>
                    download(`/companies/${c.code}/install-files`, `captain-install-${c.code}.zip`).catch(notifyError)
                  }
                >
                  Download install files
                </Button>
              </Box>
              <Group gap="xs" wrap="nowrap">
                <TextInput
                  size="xs"
                  aria-label="Install address"
                  placeholder="https://captain-admin.abc.com"
                  value={url}
                  onChange={(e) => setUrl(e.currentTarget.value)}
                  style={{ flex: 1 }}
                />
                <Button
                  size="xs"
                  variant="default"
                  disabled={!url.trim()}
                  loading={busy === "url"}
                  onClick={() =>
                    run("url", async () => {
                      await api.put(`/companies/${c.code}/install`, { admin_url: url.trim() });
                      setUrl("");
                      notifyOk("Address saved");
                    })
                  }
                >
                  Save address
                </Button>
              </Group>
            </>
          )}
          <Text size="sm" c="dimmed" mt="xs">
            Sends the saved details to the company's Captain and creates a one-time sign-in link for the org admin,{" "}
            {c.org_admin_email}.
          </Text>
          <Box>
            <Button
              size="xs"
              leftSection={<IconRocket size={14} />}
              disabled={c.shared ? !c.provisioned : !c.admin_url}
              loading={busy === "boot"}
              onClick={() => run("boot", async () => setInvite(await api.post(`/companies/${c.code}/bootstrap`)))}
            >
              Generate URL
            </Button>
          </Box>
          {invite && (
            <Alert color={invite.invite_url ? "green" : "yellow"}>
              {invite.invite_url ? (
                <Stack gap={4}>
                  <Text size="sm">
                    Send this link to {c.org_admin_email}. It works once, for 7 days, and is not kept here.
                  </Text>
                  <Code block style={{ wordBreak: "break-all" }}>
                    {invite.invite_url}
                  </Code>
                  <CopyButton value={invite.invite_url}>
                    {({ copied, copy }) => (
                      <Button size="xs" onClick={copy}>
                        {copied ? "Copied" : "Copy link"}
                      </Button>
                    )}
                  </CopyButton>
                </Stack>
              ) : (
                invite.message
              )}
            </Alert>
          )}
        </Stack>

        <Box pt="md" style={divider}>
          <Switch
            label="Active"
            checked={c.status === "active"}
            disabled={busy === "status"}
            onChange={(e) => {
              const status = e.currentTarget.checked ? "active" : "suspended";
              run("status", async () => {
                await api.put(`/companies/${c.code}`, { status });
              });
            }}
          />
        </Box>
        <Box pt="md" style={divider}>
          <Button color="red" variant="light" leftSection={<IconTrash size={16} />} onClick={() => onDelete(c)}>
            Delete company
          </Button>
        </Box>
      </Stack>
    </Drawer>
  );
}
