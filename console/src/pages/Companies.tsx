import {
  Alert,
  Box,
  ScrollArea,
  Tooltip,
  Button,
  Code,
  Drawer,
  Group,
  Modal,
  SegmentedControl,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Timeline,
  Title,
} from "@mantine/core";
import { CopyButton } from "../components/CopyButton";
import {
  IconAlertTriangle,
  IconCircleCheck,
  IconCircleDashed,
  IconBuilding,
  IconDownload,
  IconPlus,
  IconRefresh,
  IconRocket,
  IconSearch,
  IconTrash,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";

import { api, download } from "../api";
import {
  notifyError,
  notifyOk,
  PageHeader,
  QueryState,
} from "../components/common";
import { ago, when } from "../format";
import { EmptyState, matches, QuickViews, SearchBox, Section, StatusBadge, useUrlSearch } from "../components/ui";
import { C, type Tone } from "../theme";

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
  suspended: { label: "Suspended", tone: "neutral" },
};
const STATUSES = ["onboarding", "active", "suspended"] as const;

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

function Health({ c }: { c: Company }) {
  const dim = (t: string) => (
    <Text span size="sm" c="dimmed">
      {t}
    </Text>
  );
  if (c.shared && !c.provisioned)
    return (
      <StatusBadge tone="serious" icon={IconAlertTriangle} size="sm">
        Storage not created
      </StatusBadge>
    );
  if (!c.admin_url) return dim("Not installed yet");
  if (c.last_error)
    return (
      <StatusBadge tone="crit" icon={IconAlertTriangle} size="sm">
        Problem
      </StatusBadge>
    );
  if (c.last_summary)
    return (
      <Tooltip label={c.last_checked ? `Checked ${when(c.last_checked)}` : "Checked"}>
        <span>
          <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
            OK{c.last_checked ? ` · ${ago(c.last_checked)}` : ""}
          </StatusBadge>
        </span>
      </Tooltip>
    );
  return dim("Not checked yet");
}

export function CompaniesPage() {
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["companies"],
    queryFn: () => api.get<Company[]>("/companies"),
  });
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<Company | null>(null);
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();
  const removed = useQuery({
    queryKey: ["companies", "deleted"],
    queryFn: () => api.get<Company[]>("/companies?deleted=true"),
  });
  const [destroying, setDestroying] = useState<Company | null>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ["companies"] });
  const all = q.data ?? [];
  const rows = all.filter(
    (c) =>
      (view === "all" || c.status === view) &&
      matches(search, c.details.company_name, c.details.legal_name, c.code, c.org_admin_email, c.region),
  );
  const filtered = !!search.trim() || view !== "all";
  return (
    <>
      <PageHeader
        title="Companies"
        description="Stixis only: the companies using Captain. Each company has its own separate Captain; this list holds its details, where its Captain is, and a health check. No company's AI activity or evidence comes here."
        actions={
          <Button
            leftSection={<IconPlus size={16} />}
            onClick={() => setAdding(true)}
          >
            Add a company
          </Button>
        }
      />
      <Section
        flush
        title="All companies"
        description={
          q.data
            ? `${count(all.length, "company", "companies")}, ${all.filter((c) => c.status === "active").length.toLocaleString()} active. Open a row for details.`
            : undefined
        }
        actions={<SearchBox label="Search companies" placeholder="Search name, code or org admin" value={search} onChange={setSearch} />}
      >
        <Box px={20} py={14}>
          <QuickViews
            label="Show"
            value={view}
            onChange={setView}
            items={[
              { value: "all" as View, label: "All", count: q.data ? all.length : null },
              ...(["active", "onboarding", "suspended"] as const).map((s) => ({
                value: s as View,
                label: STATUS[s].label,
                count: q.data ? all.filter((c) => c.status === s).length : null,
              })),
            ]}
          />
        </Box>
        <Box style={{ borderTop: `1px solid ${C.lineSoft}` }}>
        <QueryState isLoading={q.isLoading} error={q.error}>
          {all.length === 0 ? (
            <EmptyState
              title="No companies yet"
              icon={IconBuilding}
              action={
                <Button leftSection={<IconPlus size={16} />} onClick={() => setAdding(true)}>
                  Add a company
                </Button>
              }
            >
              Add the first company that will use Captain.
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
              Try a company name, its code or the org admin's email address.
            </EmptyState>
          ) : (
            <ScrollArea>
              <Table highlightOnHover miw={820}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Company</Table.Th>
                    <Table.Th>Status</Table.Th>
                    <Table.Th>Org admin</Table.Th>
                    <Table.Th>Health</Table.Th>
                    <Table.Th ta="right">Uses, 7 days</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((c) => (
                    <Table.Tr
                      key={c.code}
                      tabIndex={0}
                      onClick={() => setOpen(c.code)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setOpen(c.code);
                        }
                      }}
                      style={{ cursor: "pointer" }}
                    >
                      <Table.Td maw={320}>
                        <Text size="sm" fw={500} c={C.heading} truncate>
                          {c.details.company_name}
                        </Text>
                        <Text fz={12} c="dimmed">
                          {c.code} · {c.environment} · {c.region}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <CompanyStatus status={c.status} />
                      </Table.Td>
                      <Table.Td c={C.secondary}>{c.org_admin_email}</Table.Td>
                      <Table.Td>
                        <Health c={c} />
                      </Table.Td>
                      <Table.Td ta="right">
                        {c.last_summary ? (
                          c.last_summary.calls_last_7_days.toLocaleString()
                        ) : (
                          <Box component="span" c="dimmed">
                            —
                          </Box>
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
      {!!removed.data?.length && <DeletedCompanies rows={removed.data} onDestroy={setDestroying} onRestored={refresh} />}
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
            setOpen(code);
          }}
        />
      )}
      <CompanyDrawer
        code={open}
        company={q.data?.find((c) => c.code === open) ?? null}
        onClose={() => setOpen(null)}
        onChanged={refresh}
        onDelete={setDeleting}
      />
      {deleting && (
        <DeleteCompany
          company={deleting}
          onClose={() => setDeleting(null)}
          onDeleted={async () => {
            setDeleting(null);
            setOpen(null);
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
  const [f, setF] = useState({
    code: "",
    company_name: "",
    legal_name: "",
    domain: "",
    country: "",
    industry: "",
    region: "westeurope",
    environment: "pilot",
    email: "",
    name: "",
  });
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof f) => (v: string) => setF({ ...f, [k]: v });
  const ready =
    /^[a-z][a-z0-9]{1,11}$/.test(f.code) &&
    f.company_name.trim() &&
    /@/.test(f.email);
  return (
    <Modal opened onClose={onClose} title="Add a company" centered size="lg">
      <Stack>
        <Group grow>
          <TextInput
            label="Company name"
            value={f.company_name}
            onChange={(e) => set("company_name")(e.currentTarget.value)}
            required
          />
          <TextInput
            label="Short code"
            description="2-12 lowercase letters/digits, used in install names"
            value={f.code}
            onChange={(e) => set("code")(e.currentTarget.value.toLowerCase())}
            required
          />
        </Group>
        <Group grow>
          <TextInput
            label="Legal name"
            value={f.legal_name}
            onChange={(e) => set("legal_name")(e.currentTarget.value)}
          />
          <TextInput
            label="Email domain"
            placeholder="abc.com"
            value={f.domain}
            onChange={(e) => set("domain")(e.currentTarget.value)}
          />
        </Group>
        <Group grow>
          <TextInput
            label="Country"
            value={f.country}
            onChange={(e) => set("country")(e.currentTarget.value)}
          />
          <TextInput
            label="Industry"
            value={f.industry}
            onChange={(e) => set("industry")(e.currentTarget.value)}
          />
        </Group>
        <Group grow>
          <TextInput
            label="Azure region"
            description="Where the company's data will live"
            value={f.region}
            onChange={(e) => set("region")(e.currentTarget.value)}
          />
          <Select
            label="Environment"
            data={["pilot", "prod"]}
            value={f.environment}
            onChange={(v) => set("environment")(v ?? "pilot")}
            allowDeselect={false}
          />
        </Group>
        <Title order={5}>Org admin</Title>
        <Group grow>
          <TextInput
            label="Email"
            value={f.email}
            onChange={(e) => set("email")(e.currentTarget.value)}
            required
          />
          <TextInput
            label="Name"
            value={f.name}
            onChange={(e) => set("name")(e.currentTarget.value)}
          />
        </Group>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={!ready}
            loading={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await api.post("/companies", {
                  code: f.code,
                  details: {
                    company_name: f.company_name.trim(),
                    legal_name: f.legal_name.trim(),
                    domains: f.domain.trim()
                      ? [f.domain.trim().toLowerCase()]
                      : [],
                    country: f.country.trim(),
                    industry: f.industry.trim(),
                  },
                  region: f.region.trim(),
                  environment: f.environment,
                  org_admin_email: f.email.trim(),
                  org_admin_name: f.name.trim(),
                });
                notifyOk("Company added");
                await onAdded(f.code);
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
  onDestroy,
  onRestored,
}: {
  rows: Company[];
  onDestroy: (c: Company) => void;
  onRestored: () => Promise<void>;
}) {
  const [restoring, setRestoring] = useState<string | null>(null);
  const restore = async (code: string) => {
    setRestoring(code);
    try {
      await api.post(`/companies/${code}/restore`);
      notifyOk("Company restored as Suspended. Set it to Active when it is ready.");
      await onRestored();
    } catch (e) {
      notifyError(e);
    } finally {
      setRestoring(null);
    }
  };
  return (
    <Box mt="lg">
      <Section
        flush
        title="Deleted companies"
        description="Data is kept, and a company can be restored, until you destroy its data."
      >
        <ScrollArea>
          <Table miw={620}>
            <Table.Tbody>
              {rows.map((c) => (
                <Table.Tr key={c.code}>
                  <Table.Td maw={320}>
                    <Text size="sm" fw={500} c={C.heading} truncate>
                      {c.details.company_name}
                    </Text>
                    <Text fz={12} c="dimmed">
                      {c.code}
                      {c.deleted_at ? ` · deleted ${ago(c.deleted_at)}` : ""}
                    </Text>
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
                        {!c.destroy_started && (
                          <Button size="xs" variant="default" loading={restoring === c.code} onClick={() => restore(c.code)}>
                            Restore
                          </Button>
                        )}
                        {c.shared && (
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

function CompanyDrawer({
  code,
  company,
  onClose,
  onChanged,
  onDelete,
}: {
  code: string | null;
  company: Company | null;
  onClose: () => void;
  onChanged: () => Promise<void>;
  onDelete: (c: Company) => void;
}) {
  const [url, setUrl] = useState("");
  const [invite, setInvite] = useState<{
    invite_url: string | null;
    message: string;
  } | null>(null);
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
  const c = company;
  const step = !c
    ? 0
    : c.last_summary
      ? 4
      : c.bootstrapped_at
        ? 3
        : c.admin_url
          ? 2
          : 1;
  const sharedStep = !c
    ? 0
    : c.last_summary
      ? 3
      : c.bootstrapped_at
        ? 2
        : c.provisioned
          ? 1
          : 0;
  return (
    <Drawer
      opened={!!code}
      onClose={() => {
        setInvite(null);
        onClose();
      }}
      title={c?.details.company_name}
      position="right"
      size="lg"
    >
      {c && (
        <Stack gap="lg">
          <Group gap={8} wrap="wrap">
            <CompanyStatus status={c.status} />
            <Text size="sm" c="dimmed">
              {c.code} · {c.environment} · {c.region} · added{" "}
              <Tooltip label={when(c.created_at)}>
                <span>{ago(c.created_at)}</span>
              </Tooltip>
            </Text>
          </Group>
          <Text className="cp-overline" mb={-6}>
            Setup
          </Text>
          {c.shared ? (
            <Timeline active={sharedStep} bulletSize={22} lineWidth={2}>
              <Timeline.Item
                title="Company storage"
                bullet={<IconBuilding size={12} />}
              >
                {c.provisioned ? (
                  <Text size="sm" c="dimmed">
                    Created. The company's Captain is at{" "}
                    <Code>{c.admin_url}</Code>
                  </Text>
                ) : (
                  <>
                    {c.last_error && (
                      <Alert color="red" mt={4}>
                        {c.last_error}
                      </Alert>
                    )}
                    <Button
                      size="xs"
                      mt={6}
                      loading={busy === "prov"}
                      onClick={() =>
                        run("prov", async () => {
                          await api.post(`/companies/${c.code}/provision`);
                        })
                      }
                    >
                      Create it now
                    </Button>
                  </>
                )}
              </Timeline.Item>
              <Timeline.Item
                title="Create the org admin's sign-in link"
                bullet={<IconRocket size={12} />}
              >
                <Text size="sm" c="dimmed">
                  Creates {c.org_admin_email} as org admin of this company, with
                  a one-time sign-in link.
                </Text>
                <Button
                  size="xs"
                  mt={6}
                  disabled={!c.provisioned}
                  loading={busy === "boot"}
                  onClick={() =>
                    run("boot", async () =>
                      setInvite(
                        await api.post(`/companies/${c.code}/bootstrap`),
                      ),
                    )
                  }
                >
                  Bootstrap
                </Button>
                {invite && (
                  <Alert mt="xs" color={invite.invite_url ? "green" : "yellow"}>
                    {invite.invite_url ? (
                      <Stack gap={4}>
                        <Text size="sm">
                          Send this link to {c.org_admin_email}. It works once,
                          for 7 days, and is not kept here.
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
              </Timeline.Item>
              <Timeline.Item
                title="Health check"
                bullet={<IconRefresh size={12} />}
              >
                {c.last_error && c.provisioned && (
                  <Alert color="red" mt={4}>
                    {c.last_error}
                  </Alert>
                )}
                {c.last_summary && (
                  <Text size="sm">
                    {count(c.last_summary.users, "user")} ({count(c.last_summary.org_admins, "org admin")}) ·{" "}
                    {count(c.last_summary.active_keys, "Captain key")} · {count(c.last_summary.calls_last_7_days, "use")} in 7 days
                  </Text>
                )}
                <Button
                  size="xs"
                  mt={6}
                  variant="default"
                  disabled={!c.provisioned}
                  loading={busy === "check"}
                  onClick={() =>
                    run("check", async () => {
                      await api.post(`/companies/${c.code}/refresh`);
                    })
                  }
                >
                  Check now
                </Button>
              </Timeline.Item>
            </Timeline>
          ) : (
            <Timeline active={step} bulletSize={22} lineWidth={2}>
              <Timeline.Item
                title="Download the install files"
                bullet={<IconDownload size={12} />}
              >
                <Text size="sm" c="dimmed">
                  OpenTofu settings for this company, Helm values and its
                  platform token. Follow deploy/opentofu/azure/README.md, then
                  put the token in the install's Key Vault and delete the file.
                </Text>
                <Button
                  size="xs"
                  mt={6}
                  variant="default"
                  onClick={() =>
                    download(
                      `/companies/${c.code}/install-files`,
                      `captain-install-${c.code}.zip`,
                    ).catch(notifyError)
                  }
                >
                  Download install files
                </Button>
              </Timeline.Item>
              <Timeline.Item
                title="Where the company's Captain is"
                bullet={<IconBuilding size={12} />}
              >
                {c.admin_url && <Code>{c.admin_url}</Code>}
                <Group mt={6} gap="xs" wrap="nowrap">
                  <TextInput
                    size="xs"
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
                        await api.put(`/companies/${c.code}/install`, {
                          admin_url: url.trim(),
                        });
                        setUrl("");
                        notifyOk("Address saved");
                      })
                    }
                  >
                    Save
                  </Button>
                </Group>
              </Timeline.Item>
              <Timeline.Item
                title="Create the org admin's sign-in link"
                bullet={<IconRocket size={12} />}
              >
                <Text size="sm" c="dimmed">
                  Sends the company details to its Captain and creates{" "}
                  {c.org_admin_email} as org admin, with a one-time sign-in
                  link.
                </Text>
                <Button
                  size="xs"
                  mt={6}
                  disabled={!c.admin_url}
                  loading={busy === "boot"}
                  onClick={() =>
                    run("boot", async () =>
                      setInvite(
                        await api.post(`/companies/${c.code}/bootstrap`),
                      ),
                    )
                  }
                >
                  Bootstrap
                </Button>
                {invite && (
                  <Alert mt="xs" color={invite.invite_url ? "green" : "yellow"}>
                    {invite.invite_url ? (
                      <Stack gap={4}>
                        <Text size="sm">
                          Send this link to {c.org_admin_email}. It works once,
                          for 7 days, and is not kept here.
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
              </Timeline.Item>
              <Timeline.Item
                title="Health check"
                bullet={<IconRefresh size={12} />}
              >
                {c.last_error && (
                  <Alert color="red" mt={4}>
                    {c.last_error}
                  </Alert>
                )}
                {c.last_summary && (
                  <Text size="sm">
                    {count(c.last_summary.users, "user")} ({count(c.last_summary.org_admins, "org admin")}) ·{" "}
                    {count(c.last_summary.active_keys, "Captain key")} · {count(c.last_summary.calls_last_7_days, "use")} in 7 days ·
                    tools: {c.last_summary.adopters.join(", ") || "none chosen"}
                  </Text>
                )}
                <Button
                  size="xs"
                  mt={6}
                  variant="default"
                  disabled={!c.admin_url}
                  loading={busy === "check"}
                  onClick={() =>
                    run("check", async () => {
                      await api.post(`/companies/${c.code}/refresh`);
                    })
                  }
                >
                  Check now
                </Button>
              </Timeline.Item>
            </Timeline>
          )}
          <Box pt="md" style={{ borderTop: `1px solid ${C.lineSoft}` }}>
            <Text className="cp-overline" mb={8} id="company-status-label">
              Status
            </Text>
            <SegmentedControl
              aria-labelledby="company-status-label"
              value={c.status}
              disabled={busy === "status"}
              data={STATUSES.map((s) => ({ value: s, label: STATUS[s].label }))}
              onChange={(s) =>
                run("status", async () => {
                  await api.put(`/companies/${c.code}`, { status: s });
                })
              }
            />
          </Box>
          <Box pt="md" style={{ borderTop: `1px solid ${C.lineSoft}` }}>
            <Button
              color="red"
              variant="light"
              leftSection={<IconTrash size={16} />}
              onClick={() => onDelete(c)}
            >
              Delete company
            </Button>
          </Box>
        </Stack>
      )}
    </Drawer>
  );
}
