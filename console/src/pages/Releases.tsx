/** Stixis console: which Captain version each company's install should run, and which it
 * runs (ADR-013). Stixis sets a version for each channel; a dedicated install follows one
 * channel or is pinned to a version. Nothing is pushed: whoever runs the install upgrades
 * it with Helm. Versions come from each install's health check. */
import { Button, Group, Modal, Select, Stack, Table, Text, TextInput, Textarea, VisuallyHidden } from "@mantine/core";
import { IconAlertTriangle, IconCircleCheck, IconRocket } from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "../api";
import { can, useMe } from "../App";
import { PageHeader, QueryState, notifyError, notifyOk } from "../components/common";
import { Code, EmptyState, Section, StatusBadge } from "../components/ui";
import { ago } from "../format";
import type { Tone } from "../theme";

interface Channel {
  name: "stable" | "early";
  version: string | null;
  notes: string;
  updated_at: string | null;
  updated_by: string | null;
}

type State = "up_to_date" | "upgrade_due" | "not_reported" | "no_target" | "shared";

export interface CompanyRelease {
  code: string;
  name: string;
  status: string;
  shared: boolean;
  channel: "stable" | "early" | null;
  pinned_version: string | null;
  target: string | null;
  running: string | null;
  state: State;
  last_checked: string | null;
}

interface Releases {
  channels: Channel[];
  companies: CompanyRelease[];
  counts: Record<State, number>;
  shared_version: string | null;
}

const CHANNEL_LABEL: Record<string, string> = { stable: "Stable", early: "Early" };
const CHANNEL_ABOUT: Record<string, string> = {
  stable: "Every install, unless moved. Put a version here once early installs have run it.",
  early: "Installs that take a version first, for example Stixis's own or a willing client.",
};

const STATE: Record<State, { label: string; tone: Tone }> = {
  up_to_date: { label: "Up to date", tone: "good" },
  upgrade_due: { label: "Upgrade due", tone: "warn" },
  not_reported: { label: "Not reported", tone: "neutral" },
  no_target: { label: "No version set", tone: "neutral" },
  shared: { label: "Shared Captain", tone: "info" },
};

/** The command whoever runs the install uses to move it to `version`. */
export function upgradeCommand(version: string): string {
  return `helm upgrade captain <chart> -n captain --reuse-values --set image.tag=${version}`;
}

const VERSION = /^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,63}$/;

export function ReleasesPage() {
  const write = can(useMe().data, "companies:write"); // a Visitor only looks
  const q = useQuery({ queryKey: ["releases"], queryFn: () => api.get<Releases>("/releases") });
  const [channel, setChannel] = useState<Channel | null>(null);
  const [company, setCompany] = useState<CompanyRelease | null>(null);
  const d = q.data;
  const due = d?.companies.filter((c) => c.state === "upgrade_due") ?? [];
  return (
    <>
      <PageHeader
        title="Releases"
        description="Which Captain version each company's install should run, and which it runs. Nothing is pushed to an install: whoever runs it upgrades it with Helm. Versions come from each install's health check (Refresh status on Companies)."
      />
      <QueryState isLoading={q.isLoading} error={q.error}>
        {d && (
          <Stack gap="lg">
            <Section title="Channels" description="The version each channel's installs should run." flush>
              <Table verticalSpacing="sm" horizontalSpacing="md">
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Channel</Table.Th>
                    <Table.Th>Version</Table.Th>
                    <Table.Th>Notes</Table.Th>
                    <Table.Th>Set</Table.Th>
                    <Table.Th><VisuallyHidden>Actions</VisuallyHidden></Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {d.channels.map((c) => (
                    <Table.Tr key={c.name}>
                      <Table.Td>
                        <Text size="sm" fw={600}>
                          {CHANNEL_LABEL[c.name]}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {CHANNEL_ABOUT[c.name]}
                        </Text>
                      </Table.Td>
                      <Table.Td>{c.version ? <Code>{c.version}</Code> : <Text size="sm" c="dimmed">Not set</Text>}</Table.Td>
                      <Table.Td>
                        <Text size="sm">{c.notes || "—"}</Text>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{c.updated_at ? `${ago(c.updated_at)} by ${c.updated_by ?? "?"}` : "—"}</Text>
                      </Table.Td>
                      <Table.Td ta="right">
                        {write && (
                          <Button size="compact-sm" variant="default" onClick={() => setChannel(c)}>
                            Set version
                          </Button>
                        )}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Section>

            <Section
              title="Installs"
              description={
                d.shared_version
                  ? `Companies on this shared Captain run version ${d.shared_version} and are upgraded with it.`
                  : "Each dedicated install follows a channel, or stays on a pinned version."
              }
              actions={
                <Group gap="xs">
                  <StatusBadge tone={due.length ? "warn" : "good"} icon={due.length ? IconAlertTriangle : IconCircleCheck} size="sm">
                    {due.length ? `${due.length} upgrade${due.length === 1 ? "" : "s"} due` : "No upgrades due"}
                  </StatusBadge>
                </Group>
              }
              flush
            >
              {d.companies.length === 0 ? (
                <EmptyState title="No companies yet" icon={IconRocket}>
                  Add a company on the Companies page.
                </EmptyState>
              ) : (
                <Table verticalSpacing="sm" horizontalSpacing="md">
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Company</Table.Th>
                      <Table.Th>Follows</Table.Th>
                      <Table.Th>Should run</Table.Th>
                      <Table.Th>Runs</Table.Th>
                      <Table.Th>Status</Table.Th>
                      <Table.Th><VisuallyHidden>Actions</VisuallyHidden></Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {d.companies.map((c) => (
                      <Table.Tr key={c.code}>
                        <Table.Td>
                          <Text size="sm" fw={600}>
                            {c.name}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {c.code}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">
                            {c.shared ? "Shared Captain" : c.pinned_version ? `Pinned to ${c.pinned_version}` : `${CHANNEL_LABEL[c.channel ?? "stable"]} channel`}
                          </Text>
                        </Table.Td>
                        <Table.Td>{c.target ? <Code>{c.target}</Code> : "—"}</Table.Td>
                        <Table.Td>{c.running ? <Code>{c.running}</Code> : "—"}</Table.Td>
                        <Table.Td>
                          <StatusBadge tone={STATE[c.state].tone} size="sm">
                            {STATE[c.state].label}
                          </StatusBadge>
                        </Table.Td>
                        <Table.Td ta="right">
                          {write && !c.shared && (
                            <Button size="compact-sm" variant="default" onClick={() => setCompany(c)} aria-label={`Change the release of ${c.name}`}>
                              Change
                            </Button>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              )}
            </Section>
            {due.length > 0 && (
              <Stack gap={4}>
                <Text size="sm" c="dimmed">
                  To upgrade an install, whoever runs it runs this with the version it should run:
                </Text>
                <Text size="sm" className="mono" style={{ wordBreak: "break-all" }}>
                  {upgradeCommand("<version>")}
                </Text>
              </Stack>
            )}
          </Stack>
        )}
      </QueryState>
      {channel && <SetChannel channel={channel} onClose={() => setChannel(null)} />}
      {company && <SetRelease company={company} onClose={() => setCompany(null)} />}
    </>
  );
}

function SetChannel({ channel, onClose }: { channel: Channel; onClose: () => void }) {
  const qc = useQueryClient();
  const [version, setVersion] = useState(channel.version ?? "");
  const [notes, setNotes] = useState(channel.notes);
  const [busy, setBusy] = useState(false);
  const bad = version.trim() !== "" && !VERSION.test(version.trim());
  return (
    <Modal opened onClose={onClose} title={`${CHANNEL_LABEL[channel.name]} channel`} centered>
      <Stack>
        <TextInput
          label="Version"
          description="The image tag every install on this channel should run, for example 0.9.3."
          value={version}
          onChange={(e) => setVersion(e.currentTarget.value)}
          error={bad ? "Letters, digits, dots, dashes, plus and underscore only" : undefined}
          data-autofocus
        />
        <Textarea label="Notes (optional)" placeholder="What changed, or a link to the release notes" value={notes} onChange={(e) => setNotes(e.currentTarget.value)} maxLength={500} autosize minRows={2} />
        <Text size="xs" c="dimmed">
          Nothing is pushed. Installs on this channel that run another version show Upgrade due until they are upgraded.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={!version.trim() || bad}
            onClick={async () => {
              setBusy(true);
              try {
                await api.put(`/releases/${channel.name}`, { version: version.trim(), notes });
                notifyOk(`${CHANNEL_LABEL[channel.name]} channel set to ${version.trim()}`);
                await qc.invalidateQueries({ queryKey: ["releases"] });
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

function SetRelease({ company, onClose }: { company: CompanyRelease; onClose: () => void }) {
  const qc = useQueryClient();
  const [channel, setChannel] = useState<string>(company.channel ?? "stable");
  const [pin, setPin] = useState(company.pinned_version ?? "");
  const [busy, setBusy] = useState(false);
  const bad = pin.trim() !== "" && !VERSION.test(pin.trim());
  return (
    <Modal opened onClose={onClose} title={`Release of ${company.name}`} centered>
      <Stack>
        <Select
          label="Channel"
          data={[
            { value: "stable", label: "Stable" },
            { value: "early", label: "Early" },
          ]}
          value={channel}
          onChange={(v) => setChannel(v ?? "stable")}
          allowDeselect={false}
        />
        <TextInput
          label="Pin to version (optional)"
          description="Keeps this install on one version whatever its channel says, for example while the client tests an upgrade. Leave empty to follow the channel."
          placeholder="e.g. 0.9.2"
          value={pin}
          onChange={(e) => setPin(e.currentTarget.value)}
          error={bad ? "Letters, digits, dots, dashes, plus and underscore only" : undefined}
        />
        {company.target && (
          <Stack gap={4}>
            <Text size="xs" c="dimmed">
              Upgrade command for whoever runs this install (with the version it should run):
            </Text>
            <Text size="xs" className="mono" style={{ wordBreak: "break-all" }}>
              {upgradeCommand(company.target)}
            </Text>
          </Stack>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={bad}
            onClick={async () => {
              setBusy(true);
              try {
                await api.put(`/companies/${encodeURIComponent(company.code)}/release`, {
                  channel,
                  pinned_version: pin.trim() || null,
                });
                notifyOk("Release saved");
                await qc.invalidateQueries({ queryKey: ["releases"] });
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
