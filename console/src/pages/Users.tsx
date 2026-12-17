import {
  ActionIcon,
  Autocomplete,
  Box,
  Button,
  Checkbox,
  Group,
  Menu,
  Modal,
  PasswordInput,
  ScrollArea,
  Select,
  SimpleGrid,
  Stack,
  Table,
  Text,
  TextInput,
  VisuallyHidden,
} from "@mantine/core";
import {
  IconCircleCheck,
  IconCircleDashed,
  IconDots,
  IconPencil,
  IconSearch,
  IconUserCheck,
  IconUserOff,
  IconUserPlus,
  IconUsers,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  AttributeBadges,
} from "../components/Attributes";

import { api, type UserView } from "../api";
import { SafeDeleteModal } from "../components/SafeDelete";
import { TeamInput } from "../components/TeamInput";
import { can, useMe, useStixis, roleText } from "../App";
import { notifyError, notifyOk, PageHeader, QueryState } from "../components/common";
import { EmptyState, matches, QuickViews, SearchBox, Section, StatusBadge, useNewFromAddress, useUrlSearch, Who } from "../components/ui";
import { C } from "../theme";

/** What each console access level lets someone do, in plain words. */
export const ROLE_HELP: Record<string, string> = {
  "org-admin": "Runs Captain for the company: users, keys, AI keys, settings",
  approver: "Approves or rejects AI actions that wait for a person",
  finops: "Sees AI spending and sets budgets",
  auditor: "Reads the audit trail and reports",
  viewer: "Sees the dashboards, changes nothing",
  content_reviewer:
    "May read the text of held prompts (sensitive; give rarely)",
  "platform-admin": "Full access: companies, releases, Stixis staff and audit",
  visitor: "View only: sees companies, releases, staff and audit; cannot add or change anything",
};

/** The two roles a Stixis staff member can be given. */
const STAFF_ROLES = [
  { value: "platform-admin", label: "Platform admin" },
  { value: "visitor", label: "Visitor" },
];

/** Same rules the server applies; it checks again. */
function passwordProblem(p: string): string | null {
  if (p.length < 6) return "At least 6 characters";
  if (p.length > 128) return "At most 128 characters";
  if (p !== p.trim()) return "Must not start or end with a space";
  if (!/[A-Za-z]/.test(p) || !/[0-9]/.test(p)) return "Needs a letter and a number";
  return null;
}

const JOB_TITLES = [
  "Trainee",
  "Intern",
  "Developer",
  "Senior developer",
  "Tech lead",
  "Architect",
  "QA engineer",
  "Data scientist",
  "Manager",
  "Director",
  "HR",
  "Finance",
  "Sales",
  "Support",
  "Marketing",
  "Legal",
];

export const ROLES = [
  "org-admin",
  "approver",
  "finops",
  "auditor",
  "viewer",
  "content_reviewer",
];

type View = "all" | "active" | "console" | "inactive";
const VIEWS: { value: View; label: string; test: (u: UserView) => boolean }[] = [
  { value: "all", label: "All", test: () => true },
  { value: "active", label: "Active", test: (u) => u.active },
  { value: "console", label: "Console access", test: (u) => u.roles.length > 0 },
  { value: "inactive", label: "Deactivated", test: (u) => !u.active },
];

export function UsersPage() {
  const stixis = useStixis();
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({
    queryKey: ["users"],
    queryFn: () => api.get<UserView[]>("/users"),
  });
  const write = can(me, "users:write");
  const [editing, setEditing] = useState<UserView | "new" | null>(null);
  const [leaving, setLeaving] = useState<UserView | null>(null);
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();
  useNewFromAddress(() => setEditing("new"), write);

  const setActive = async (u: UserView, active: boolean) => {
    try {
      const r = await api.put<UserView>(`/users/${encodeURIComponent(u.id)}`, {
        active,
      });
      notifyOk(
        active
          ? "User reactivated"
          : `User deactivated; ${r.keys_revoked ?? 0} key(s) revoked`,
      );
      await qc.invalidateQueries({ queryKey: ["users"] });
      await qc.invalidateQueries({ queryKey: ["keys"] });
    } catch (e) {
      notifyError(e);
    }
  };

  const all = q.data ?? [];
  const test = VIEWS.find((v) => v.value === view)!.test;
  const rows = all.filter(
    (u) =>
      test(u) &&
      matches(
        search,
        u.name,
        u.email,
        u.team,
        u.job_title,
        ...Object.entries(u.attributes ?? {}).map(([k, v]) => `${k} ${v}`),
      ),
  );
  // The column shows only once someone has attributes, to keep the table short.
  const withAttributes = all.some((u) => Object.keys(u.attributes ?? {}).length > 0);
  const filtered = !!search.trim() || view !== "all";
  const noun = stixis ? "staff" : "people";

  return (
    <>
      <PageHeader
        title={stixis ? "Stixis staff" : "Users"}
        description={
          stixis
            ? "Stixis people who run this console. Platform admins have all access; Visitors can only view and cannot add or change anything. Deactivating someone ends their access."
            : "Everyone at your company who uses AI through Captain. Most people need no console access: they only use AI with their Captain key. Deactivating someone ends their access and revokes their keys."
        }
        actions={
          write && (
            <Button
              leftSection={<IconUserPlus size={16} />}
              onClick={() => setEditing("new")}
            >
              Add user
            </Button>
          )
        }
      />
      {leaving && (
        <SafeDeleteModal
          what={`${leaving.name} (${leaving.email})`}
          actionLabel="Deactivate"
          checkPath={`/users/${encodeURIComponent(leaving.id)}/delete-check`}
          effect="Their console access ends. They are kept (not erased) and can be reactivated; their activity stays in reports."
          details={(c) =>
            c.active_keys ? (
              <Text size="sm">
                Their {c.active_keys} active Captain key(s) will be revoked.
              </Text>
            ) : null
          }
          onConfirm={() =>
            api.put(`/users/${encodeURIComponent(leaving.id)}`, { active: false })
          }
          onClose={() => setLeaving(null)}
          onDeleted={() =>
            Promise.all([
              qc.invalidateQueries({ queryKey: ["users"] }),
              qc.invalidateQueries({ queryKey: ["keys"] }),
            ])
          }
        />
      )}
      {stixis ? (
        <StaffModal
          key={
            editing === null ? "closed" : editing === "new" ? "new" : editing.id
          }
          user={editing}
          onClose={() => setEditing(null)}
        />
      ) : (
        <UserModal
          key={
            editing === null ? "closed" : editing === "new" ? "new" : editing.id
          }
          user={editing}
          onClose={() => setEditing(null)}
        />
      )}
      <Section
        flush
        title={stixis ? "Staff" : "People"}
        description={
          q.data
            ? `${all.length.toLocaleString()} ${stixis ? "staff" : all.length === 1 ? "person" : "people"}, ${all.filter((u) => u.active).length.toLocaleString()} active`
            : undefined
        }
        actions={
          <SearchBox
            label={`Search ${noun}`}
            placeholder="Search name, email or team"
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
                title="No users yet"
                icon={IconUsers}
                action={
                  write && (
                    <Button
                      leftSection={<IconUserPlus size={16} />}
                      onClick={() => setEditing("new")}
                    >
                      Add user
                    </Button>
                  )
                }
              >
                Add the people who use AI through Captain. Most only need a
                Captain key, not console access.
              </EmptyState>
            ) : rows.length === 0 ? (
              <EmptyState
                title="No one matches"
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
                Try another name, email or team.
              </EmptyState>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={860}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Person</Table.Th>
                      {stixis ? (
                        <Table.Th>Mobile</Table.Th>
                      ) : (
                        <>
                          <Table.Th>Job title</Table.Th>
                          <Table.Th>Team</Table.Th>
                        </>
                      )}
                      {withAttributes && <Table.Th>Attributes</Table.Th>}
                      <Table.Th>{stixis ? "Role" : "Console access"}</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th w={56}>
                        <VisuallyHidden>Actions</VisuallyHidden>
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((u) => (
                      <Table.Tr key={u.id}>
                        <Table.Td maw={300}>
                          <Who name={u.name} sub={u.email} />
                        </Table.Td>
                        {stixis ? (
                          <Table.Td>{u.mobile || <Dash />}</Table.Td>
                        ) : (
                          <>
                            <Table.Td>{u.job_title || <Dash />}</Table.Td>
                            <Table.Td>{u.team || <Dash />}</Table.Td>
                          </>
                        )}
                        {withAttributes && (
                          <Table.Td maw={260}>
                            <AttributeBadges attributes={u.attributes} />
                          </Table.Td>
                        )}
                        <Table.Td>
                          {u.roles.length ? (
                            <Group gap={6}>
                              {u.roles.map((r) => (
                                <StatusBadge key={r} tone="neutral" size="sm">
                                  {roleText([r], false)}
                                </StatusBadge>
                              ))}
                            </Group>
                          ) : (
                            <Text size="sm" c="dimmed">
                              Uses AI only
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          {u.active ? (
                            <StatusBadge tone="good" icon={IconCircleCheck} size="sm">
                              Active
                            </StatusBadge>
                          ) : (
                            <StatusBadge tone="neutral" icon={IconCircleDashed} size="sm">
                              Deactivated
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
                                  aria-label={`Actions for ${u.name}`}
                                >
                                  <IconDots size={18} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                <Menu.Item
                                  leftSection={<IconPencil size={16} />}
                                  onClick={() => setEditing(u)}
                                >
                                  Edit
                                </Menu.Item>
                                <Menu.Divider />
                                {u.active ? (
                                  <Menu.Item
                                    color="red"
                                    leftSection={<IconUserOff size={16} />}
                                    onClick={() => setLeaving(u)}
                                  >
                                    Deactivate
                                  </Menu.Item>
                                ) : (
                                  <Menu.Item
                                    leftSection={<IconUserCheck size={16} />}
                                    onClick={() => void setActive(u, true)}
                                  >
                                    Reactivate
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
    </>
  );
}

function Dash() {
  return (
    <Text span size="sm" c="dimmed">
      —
    </Text>
  );
}

function UserModal({
  user,
  onClose,
}: {
  user: UserView | "new" | null;
  onClose: () => void;
}) {
  const stixis = useStixis();
  const qc = useQueryClient();
  const isNew = user === "new";
  const existing = user && user !== "new" ? user : null;
  const [email, setEmail] = useState(existing?.email ?? "");
  const [name, setName] = useState(existing?.name ?? "");
  const [team, setTeam] = useState(existing?.team ?? "");
  const [jobTitle, setJobTitle] = useState(existing?.job_title ?? "");
  const [roles, setRoles] = useState<string[]>(existing?.roles ?? []);
  const [busy, setBusy] = useState(false);
  return (
    <Modal
      opened={user !== null}
      onClose={onClose}
      title={isNew ? "Add user" : `Edit ${existing?.email ?? ""}`}
      size="lg"
    >
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            if (isNew)
              await api.post("/users", {
                email,
                name,
                team: team || null,
                job_title: jobTitle || null,
                roles,
              });
            else if (existing)
              await api.put(`/users/${encodeURIComponent(existing.id)}`, {
                name,
                team,
                job_title: jobTitle,
                roles,
              });
            notifyOk(isNew ? "User added" : "User updated");
            await qc.invalidateQueries({ queryKey: ["users"] });
            await qc.invalidateQueries({ queryKey: ["teams"] });
            onClose();
          } catch (err) {
            notifyError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Stack>
          <SimpleGrid cols={{ base: 1, xs: 2 }}>
            <TextInput
              label="Email"
              description="Must match the email they sign in with"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.currentTarget.value)}
              disabled={!isNew}
              required
            />
            <TextInput
              label="Name"
              description="As it shows in reports"
              value={name}
              onChange={(e) => setName(e.currentTarget.value)}
              required
            />
            <Autocomplete
              label="Job title"
              description="For reports; does not change access"
              placeholder="e.g. Developer"
              data={JOB_TITLES}
              value={jobTitle}
              onChange={setJobTitle}
            />
            <TeamInput value={team} onChange={setTeam} />
          </SimpleGrid>
          <Checkbox.Group
            label="Access to the Captain console"
            description="Leave all unticked for people who only use AI (most developers, trainees, HR...)."
            value={roles}
            onChange={setRoles}
          >
            <Stack
              gap={10}
              mt={8}
              p={14}
              style={{ border: `1px solid ${C.line}`, borderRadius: 10 }}
            >
              {(stixis ? ["platform-admin"] : ROLES).map((r) => (
                <Checkbox
                  key={r}
                  value={r}
                  label={roleText([r], false)}
                  description={ROLE_HELP[r]}
                />
              ))}
            </Stack>
          </Checkbox.Group>
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={busy}>
              {isNew ? "Add user" : "Save"}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Add or edit Stixis staff: name, email, mobile, password and one of two roles. */
function StaffModal({
  user,
  onClose,
}: {
  user: UserView | "new" | null;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const isNew = user === "new";
  const existing = user && user !== "new" ? user : null;
  const [first, setFirst] = useState(existing?.first_name ?? "");
  const [last, setLast] = useState(existing?.last_name ?? "");
  const [email, setEmail] = useState(existing?.email ?? "");
  const [mobile, setMobile] = useState(existing?.mobile ?? "");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [role, setRole] = useState<string | null>(existing?.roles[0] ?? null);
  const [busy, setBusy] = useState(false);
  const changing = password.length > 0 || confirm.length > 0;
  const passwordError = changing ? passwordProblem(password) : null;
  const confirmError = confirm && confirm !== password ? "The two passwords are not the same" : null;
  const ready =
    !!first.trim() &&
    !!last.trim() &&
    !!email.trim() &&
    !!mobile.trim() &&
    !!role &&
    (isNew ? !!password : true) &&
    (changing ? !passwordError && password === confirm : true);
  return (
    <Modal
      opened={user !== null}
      onClose={onClose}
      title={isNew ? "Add Stixis staff" : `Edit ${existing?.email ?? ""}`}
      size="lg"
    >
      <form
        autoComplete="off"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          try {
            if (isNew)
              await api.post("/users", {
                email: email.trim(),
                first_name: first.trim(),
                last_name: last.trim(),
                mobile: mobile.trim(),
                password,
                roles: [role],
              });
            else if (existing)
              await api.put(`/users/${encodeURIComponent(existing.id)}`, {
                first_name: first.trim(),
                last_name: last.trim(),
                mobile: mobile.trim(),
                roles: [role],
                ...(changing ? { password } : {}),
              });
            notifyOk(isNew ? "Staff member added" : "Staff member updated");
            await qc.invalidateQueries({ queryKey: ["users"] });
            onClose();
          } catch (err) {
            notifyError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Stack>
          <SimpleGrid cols={{ base: 1, xs: 2 }}>
            <TextInput
              label="First name"
              value={first}
              onChange={(e) => setFirst(e.currentTarget.value)}
              required
            />
            <TextInput
              label="Last name"
              value={last}
              onChange={(e) => setLast(e.currentTarget.value)}
              required
            />
            <TextInput
              label="Email"
              placeholder="name@stixis.com"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.currentTarget.value)}
              disabled={!isNew}
              required
            />
            <TextInput
              label="Mobile"
              placeholder="+91 98765 43210"
              type="tel"
              value={mobile}
              onChange={(e) => setMobile(e.currentTarget.value)}
              required
            />
            <PasswordInput
              label={isNew ? "Password" : "New password"}
              autoComplete="new-password"
              value={password}
              onChange={(e) => setPassword(e.currentTarget.value)}
              error={passwordError}
              required={isNew}
            />
            <PasswordInput
              label="Confirm password"
              autoComplete="new-password"
              value={confirm}
              onChange={(e) => setConfirm(e.currentTarget.value)}
              error={confirmError}
              required={isNew || changing}
            />
          </SimpleGrid>
          <Text size="xs" c="dimmed" mt={-8}>
            {isNew
              ? "Email is what they sign in with. Password: at least 6 characters, with a letter and a number."
              : "Leave the password blank to keep the current one. A new one needs at least 6 characters, with a letter and a number."}
          </Text>
          <Select
            label="Role"
            description={role ? ROLE_HELP[role] : "Platform admin has all access; Visitor can only view"}
            placeholder="Choose a role"
            data={STAFF_ROLES}
            value={role}
            onChange={setRole}
            allowDeselect={false}
            required
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={busy} disabled={!ready}>
              {isNew ? "Add staff" : "Save"}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
