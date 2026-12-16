import { Alert, Box, Button, FileButton, Group, List, Modal, MultiSelect, NumberInput, ScrollArea, Select, SimpleGrid, Stack, Table, Text, TextInput, Textarea, Tooltip, VisuallyHidden } from "@mantine/core";
import { IconDownload, IconFileText, IconFlask, IconListCheck, IconPencil, IconShieldCheck, IconUpload } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api, ApiError, download, type ContentLogging, type PolicyDocument, type PolicyHistory, type PolicyInfo, type PolicyProposal, type RegisterEntry, type SimulationResult, type UserView } from "../api";
import { can, useMe } from "../App";
import { DecisionBadge, PageHeader, QueryState, notifyError, notifyOk } from "../components/common";
import { Code, EmptyState, Section, StatusBadge } from "../components/ui";
import { when } from "../format";
import { C } from "../theme";

const LEVELS = [
  { value: "TIER_1", label: "Critical" },
  { value: "TIER_2", label: "High" },
  { value: "TIER_3", label: "Medium" },
  { value: "TIER_4", label: "Low" },
];

type Tone = "crit" | "warn" | "neutral";
type Cell = [string, Tone];

/** A rule's setting in plain words. An unknown setting is shown as it is, never guessed. */
const words = (map: Record<string, Cell>) => (v: unknown): Cell =>
  map[String(v)] ?? [v === undefined || v === null ? "–" : String(v), "neutral"];
const REFUSE: Record<string, Cell> = {
  block: ["Refused", "crit"],
  log: ["Allowed, recorded", "neutral"],
  off: ["Not checked", "neutral"],
};
const ONLY = (...keys: string[]) => Object.fromEntries(keys.map((k) => [k, REFUSE[k]!]));

interface Check {
  key: string;
  label: string;
  /** The choices an org admin has, strictest first. Absent: a number. */
  choices?: Record<string, Cell>;
}
const CHECKS: Check[] = [
  { key: "secrets", label: "A password or secret key is in the message", choices: ONLY("block", "log") },
  { key: "pii", label: "Personal data is in the message (names, emails, numbers)", choices: { mask: ["Hidden, then sent", "warn"], log: REFUSE.log! } },
  { key: "injection", label: "The message tries to override the AI's instructions", choices: ONLY("block", "off") },
  { key: "personal_use", label: "The request is personal, not work", choices: ONLY("block", "log") },
  { key: "work_only", label: "Nothing shows the message is about work", choices: ONLY("block", "off") },
  {
    key: "approval_scope",
    label: "An AI agent that acts on its own wants to use a tool",
    choices: { all: ["Needs approval", "warn"], high_impact: ["Risky tools need approval", "warn"], none: ["No approval", "neutral"] },
  },
  {
    key: "streaming",
    label: "When is the AI's answer checked?",
    choices: {
      buffer: ["In full, before it is shown", "neutral"],
      chunk: ["Piece by piece, as it appears", "neutral"],
      passthrough_async_check: ["After it is shown", "neutral"],
      passthrough: ["Recorded only", "neutral"],
    },
  },
  { key: "max_output_tokens", label: "Longest answer" },
];
const say = (c: Check, v: unknown): Cell =>
  c.choices ? words(c.choices)(v) : [typeof v === "number" ? `${v.toLocaleString()} tokens` : "–", "neutral"];

// Only what the policy itself decides on; size and banned words are refused before it.
const CONTENTS = [
  { value: "PII", label: "Personal data" },
  { value: "SECRET", label: "A password or secret key" },
  { value: "INJECTION", label: "A trick to override instructions" },
  { value: "PERSONAL_USE", label: "A personal request" },
  { value: "NOT_WORK_RELATED", label: "Nothing about work" },
];
const CHANNELS = ["API", "SDK", "MCP", "IDE", "BROWSER", "HOOK", "DESKTOP"];

type Draft = Record<string, Record<string, string | number>>;

export function PolicyPage() {
  const me = useMe().data;
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["policy"], queryFn: () => api.get<PolicyInfo>("/policy"), retry: false });
  const tiers = q.data?.tiers ?? {};
  const standard = q.data?.standard ?? {};
  const levels = LEVELS.filter((l) => tiers[l.value]);
  const bundle = q.data?.bundle;
  const rules = q.data?.attribute_rules ?? [];
  const canEdit = can(me, "policy:publish");
  const [draft, setDraft] = useState<Draft | null>(null); // set while editing
  const [saving, setSaving] = useState(false);

  const value = (tier: string, key: string) => draft?.[tier]?.[key] ?? tiers[tier]?.[key];
  const set = (tier: string, key: string, v: string | number) => setDraft((d) => ({ ...d, [tier]: { ...d?.[tier], [key]: v } }));
  // What differs from what applies now: this is what is sent.
  const changes: Draft = {};
  for (const l of levels)
    for (const c of CHECKS) {
      const v = draft?.[l.value]?.[c.key];
      if (v !== undefined && v !== tiers[l.value]?.[c.key]) changes[l.value] = { ...changes[l.value], [c.key]: v };
    }
  const changed = Object.keys(changes).length > 0;
  const differs = (tier: string, key: string) => standard[tier]?.[key] !== undefined && standard[tier]?.[key] !== tiers[tier]?.[key];
  const own = q.data?.company;
  const hist = useQuery({ queryKey: ["policy-history"], queryFn: () => api.get<PolicyHistory>("/policy/history"), retry: false });
  const review = hist.data?.review_required === true;

  return (
    <>
      <PageHeader title="Policy" description="What Captain checks on every AI request, and a way to try one out." />
      <Stack gap="lg">
        <Section
          flush
          title="What Captain checks"
          description="Each AI use has a risk level, set on the AI Register. A higher risk level means stricter checks."
          actions={
            <Group gap="xs">
              {bundle && (
                <StatusBadge tone="info" icon={IconShieldCheck}>
                  Standard {String(bundle.version)}
                  {own ? ` · your changes v${own.version}` : ""}
                </StatusBadge>
              )}
              {canEdit && q.data?.configurable && !draft && (
                <Button size="xs" variant="default" leftSection={<IconPencil size={14} />} onClick={() => setDraft({})}>
                  Change rules
                </Button>
              )}
              {draft && (
                <>
                  <Button size="xs" variant="default" onClick={() => setDraft(null)}>
                    Cancel
                  </Button>
                  <Button size="xs" disabled={!changed} onClick={() => setSaving(true)}>
                    Save changes
                  </Button>
                </>
              )}
            </Group>
          }
        >
          <QueryState isLoading={q.isLoading} error={q.error}>
            {levels.length === 0 ? (
              <EmptyState title="No policy details to show" icon={IconShieldCheck} />
            ) : (
              <>
                {canEdit && q.data && !q.data.configurable && (
                  <Alert color="yellow" m={16}>
                    The policy in use does not take company settings yet. Ask your technical team to deploy the current policy bundle.
                  </Alert>
                )}
                <ScrollArea>
                  <Table highlightOnHover miw={860}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th w={320}>If…</Table.Th>
                        {levels.map((l) => (
                          <Table.Th key={l.value}>{l.label} risk</Table.Th>
                        ))}
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {CHECKS.map((c) => (
                        <Table.Tr key={c.key}>
                          <Table.Td>
                            <Text size="sm" fw={500} c={C.heading}>
                              {c.label}
                            </Text>
                          </Table.Td>
                          {levels.map((l) => {
                            if (draft) {
                              const v = value(l.value, c.key);
                              return (
                                <Table.Td key={l.value}>
                                  {c.choices ? (
                                    <Select
                                      size="xs"
                                      aria-label={`${c.label}, ${l.label} risk`}
                                      data={Object.entries(c.choices).map(([k, [label]]) => ({ value: k, label }))}
                                      value={String(v)}
                                      onChange={(x) => x && set(l.value, c.key, x)}
                                      allowDeselect={false}
                                    />
                                  ) : (
                                    <NumberInput
                                      size="xs"
                                      aria-label={`${c.label}, ${l.label} risk`}
                                      min={256}
                                      max={32768}
                                      step={256}
                                      value={typeof v === "number" ? v : 0}
                                      onChange={(x) => typeof x === "number" && set(l.value, c.key, x)}
                                    />
                                  )}
                                </Table.Td>
                              );
                            }
                            const [text, tone] = say(c, tiers[l.value]?.[c.key]);
                            return (
                              <Table.Td key={l.value}>
                                <Group gap={6} wrap="nowrap">
                                  {tone === "neutral" ? (
                                    <Text size="sm">{text}</Text>
                                  ) : (
                                    <StatusBadge tone={tone} size="sm">
                                      {text}
                                    </StatusBadge>
                                  )}
                                  {differs(l.value, c.key) && (
                                    <Tooltip label="Changed from Captain's standard">
                                      <Text span fz={11} c="dimmed">
                                        (yours)
                                      </Text>
                                    </Tooltip>
                                  )}
                                </Group>
                              </Table.Td>
                            );
                          })}
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </ScrollArea>
                <Box px={20} py={12} style={{ borderTop: `1px solid ${C.lineSoft}` }}>
                  <Text size="sm">At every level, a model or tool that the AI use does not list is refused. Results that tools send back are always checked.</Text>
                  <Text fz={12} c="dimmed" mt={4}>
                    {own
                      ? `Your rules last changed ${when(own.at)} by ${own.changed_by}${own.reason ? `: ${own.reason}` : ""}. `
                      : "These are Captain's standard rules. "}
                    {q.data?.configurable
                      ? "Org admins can change them; making a check weaker needs an approval reference, and every change is recorded."
                      : "They are changed by your technical team."}
                  </Text>
                </Box>
              </>
            )}
          </QueryState>
        </Section>
        {rules.length > 0 && (
          <Section flush title="Your company's extra rules" description="Based on who is asking or which AI use it is. The first rule that matches decides.">
            <ScrollArea>
              <Table highlightOnHover miw={760}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Rule</Table.Th>
                    <Table.Th>When</Table.Th>
                    <Table.Th>Then</Table.Th>
                    <Table.Th>Message people see</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rules.map((r) => (
                    <Table.Tr key={r.id}>
                      <Table.Td>
                        <Code>{r.id}</Code>
                        {r.description && (
                          <Text fz={12} c="dimmed" mt={4}>
                            {r.description}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{r.summary}</Text>
                      </Table.Td>
                      <Table.Td style={{ whiteSpace: "nowrap" }}>
                        <StatusBadge tone={r.effect === "block" ? "crit" : "warn"} size="sm">
                          {r.effect === "block" ? "Refused" : "Tool use needs approval"}
                        </StatusBadge>
                      </Table.Td>
                      <Table.Td>
                        <Text size="sm">{r.message}</Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </ScrollArea>
          </Section>
        )}
        <KeptText />
        <PolicyLifecycle canEdit={canEdit} meId={me?.id} />
        <PolicyDocuments canEdit={canEdit} />
        <TryRequest hasRules={rules.length > 0} />
      </Stack>
      {saving && (
        <SaveRules
          review={review}
          changes={changes}
          onClose={() => setSaving(false)}
          onSaved={async () => {
            setSaving(false);
            setDraft(null);
            await qc.invalidateQueries({ queryKey: ["policy"] });
          }}
        />
      )}
    </>
  );
}

const SETTING_NAME = Object.fromEntries(CHECKS.map((c) => [c.key, c.label]));

/** Says what changes, asks why, and asks for an approval reference when a check gets weaker. */
function SaveRules({ changes, review, onClose, onSaved }: { changes: Draft; review: boolean; onClose: () => void; onSaved: () => Promise<void> }) {
  const [reason, setReason] = useState("");
  const [approval, setApproval] = useState("");
  const [needsApproval, setNeedsApproval] = useState(false);
  const [busy, setBusy] = useState(false);
  const rows = Object.entries(changes).flatMap(([tier, v]) =>
    Object.entries(v).map(([key, to]) => {
      const c = CHECKS.find((x) => x.key === key)!;
      return `${LEVELS.find((l) => l.value === tier)?.label ?? tier} risk: ${SETTING_NAME[key]} becomes "${say(c, to)[0]}"`;
    }),
  );
  return (
    <Modal opened onClose={onClose} title="Save your policy changes" centered size="lg">
      <Stack>
        <List size="sm" spacing={4}>
          {rows.map((r) => (
            <List.Item key={r}>{r}</List.Item>
          ))}
        </List>
        <Textarea label="Why? (recorded)" value={reason} onChange={(e) => setReason(e.currentTarget.value)} autosize minRows={2} maxLength={500} />
        {needsApproval && (
          <>
            <Alert color="yellow">This makes checks weaker. Enter the approval reference, for example a ticket number.</Alert>
            <TextInput label="Approval reference" value={approval} onChange={(e) => setApproval(e.currentTarget.value)} required />
          </>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button
            loading={busy}
            disabled={!reason.trim() || (needsApproval && !approval.trim())}
            onClick={async () => {
              setBusy(true);
              try {
                const body = { tiers: changes, reason: reason.trim(), approval_ref: approval.trim() || null };
                if (review) {
                  await api.post("/policy/proposals", body);
                  notifyOk("Sent for approval. Nothing changes until a second admin approves it.");
                } else {
                  await api.put("/policy/settings", body);
                  notifyOk("Policy saved. It applies to new requests within a minute.");
                }
                await onSaved();
              } catch (e) {
                if (e instanceof ApiError && e.code === "APPROVAL_REQUIRED") setNeedsApproval(true);
                else notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            {review ? "Send for approval" : "Save"}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** How long the masked text of requests is kept, per risk level. Set by the install, not here. */
function KeptText() {
  const q = useQuery({ queryKey: ["content-logging"], queryFn: () => api.get<ContentLogging>("/content-logging"), retry: false });
  const d = q.data;
  if (!d || typeof d.enabled !== "boolean") return null;
  const words = (n: number) => (n <= 0 ? "Not kept (details only)" : `${n} day${n === 1 ? "" : "s"}`);
  return (
    <Section
      title="How long request text is kept"
      description="Passwords and personal details are hidden before saving. The AI's answers are never kept. Your technical team sets these times."
    >
      {!d.enabled ? (
        <Text size="sm">No request text is kept.</Text>
      ) : (
        <Table withRowBorders verticalSpacing="xs">
          <Table.Tbody>
            {LEVELS.map((l) => (
              <Table.Tr key={l.value}>
                <Table.Td>{l.label} risk</Table.Td>
                <Table.Td>{words(d.by_tier[l.value] ?? d.default_days)}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      )}
    </Section>
  );
}

/** A change is drafted, a second admin approves it, and any earlier version can be restored. */
function PolicyLifecycle({ canEdit, meId }: { canEdit: boolean; meId?: string }) {
  const qc = useQueryClient();
  const hist = useQuery({ queryKey: ["policy-history"], queryFn: () => api.get<PolicyHistory>("/policy/history"), retry: false });
  const props = useQuery({ queryKey: ["policy-proposals"], queryFn: () => api.get<PolicyProposal[]>("/policy/proposals"), retry: false });
  const [back, setBack] = useState<number | null>(null);
  const [reason, setReason] = useState("");
  const [approval, setApproval] = useState("");
  const [busy, setBusy] = useState(false);
  const versions = Array.isArray(hist.data?.versions) ? hist.data.versions : [];
  const proposals = Array.isArray(props.data) ? props.data : [];
  const review = hist.data?.review_required === true;
  if (!hist.data || (versions.length === 0 && proposals.length === 0)) return null;
  const refresh = async () => {
    await qc.invalidateQueries({ queryKey: ["policy"] });
    await qc.invalidateQueries({ queryKey: ["policy-history"] });
    await qc.invalidateQueries({ queryKey: ["policy-proposals"] });
  };
  const decide = async (p: PolicyProposal, action: "approve" | "reject") => {
    try {
      await api.post(`/policy/proposals/${p.id}/${action}`, {});
      notifyOk(action === "approve" ? `Published as version ${p.base_version + 1}.` : "Done.");
      await refresh();
    } catch (e) {
      notifyError(e);
    }
  };
  const summary = (t: Record<string, Record<string, unknown>>) =>
    Object.keys(t).length === 0
      ? "Captain's standard levels"
      : Object.entries(t)
          .map(([tier, v]) => `${LEVELS.find((l) => l.value === tier)?.label ?? tier}: ${Object.keys(v).map((k) => SETTING_NAME[k] ?? k).join(", ")}`)
          .join(" · ");
  const waiting = proposals.filter((p) => p.status === "pending");
  return (
    <Section
      title="Changes and history"
      description={
        review
          ? "A change is drafted, then a second admin approves it before it takes effect."
          : "Every saved change is a version. Going back saves the old settings as a new version."
      }
    >
      <Stack gap="sm">
        {waiting.map((p) => (
          <Box key={p.id} p="sm" style={{ border: `1px solid ${C.line}`, borderRadius: 8 }}>
            <Group justify="space-between" align="flex-start">
              <Stack gap={2}>
                <Text size="sm" fw={600}>
                  {p.proposed_by} drafted a change · {when(p.at)}
                </Text>
                <Text size="sm">{summary(p.tiers)}</Text>
                {p.reason && <Text size="xs" c="dimmed">Why: {p.reason}</Text>}
                {p.stale && <Text size="xs" c="red">The policy changed after this was drafted. Draft it again.</Text>}
              </Stack>
              {canEdit && (
                <Group gap="xs">
                  {p.proposed_by !== meId && !p.stale && (
                    <Button size="xs" onClick={() => decide(p, "approve")}>
                      Approve and publish
                    </Button>
                  )}
                  <Button size="xs" variant="default" onClick={() => decide(p, "reject")}>
                    {p.proposed_by === meId ? "Withdraw" : "Reject"}
                  </Button>
                </Group>
              )}
            </Group>
          </Box>
        ))}
        {versions.length > 0 && (
          <Table withRowBorders verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Version</Table.Th>
                <Table.Th>Changed by</Table.Th>
                <Table.Th>Why</Table.Th>
                <Table.Th />
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {versions.map((v) => (
                <Table.Tr key={v.version}>
                  <Table.Td>
                    v{v.version}
                    {v.version === hist.data?.current ? " (in force)" : ""}
                  </Table.Td>
                  <Table.Td>
                    {v.changed_by}
                    <Text size="xs" c="dimmed">{when(v.at)}</Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{v.reason || "–"}</Text>
                    <Text size="xs" c="dimmed">{summary(v.tiers)}</Text>
                  </Table.Td>
                  <Table.Td>
                    {canEdit && v.version !== hist.data?.current && (
                      <Button size="compact-xs" variant="default" onClick={() => setBack(v.version)}>
                        Go back to this
                      </Button>
                    )}
                  </Table.Td>
                </Table.Tr>
              ))}
              <Table.Tr>
                <Table.Td>Standard</Table.Td>
                <Table.Td colSpan={2}>
                  <Text size="sm" c="dimmed">Captain's own levels, without your changes</Text>
                </Table.Td>
                <Table.Td>
                  {canEdit && hist.data.current !== 0 && (
                    <Button size="compact-xs" variant="default" onClick={() => setBack(0)}>
                      Go back to this
                    </Button>
                  )}
                </Table.Td>
              </Table.Tr>
            </Table.Tbody>
          </Table>
        )}
      </Stack>
      {back !== null && (
        <Modal opened onClose={() => setBack(null)} title={back === 0 ? "Go back to the standard levels" : `Go back to version ${back}`} centered>
          <Stack>
            <Text size="sm">
              {review ? "This is sent for approval like any other change." : "It applies to new requests within a minute."} History is kept: this becomes a new version.
            </Text>
            <Textarea label="Why? (recorded)" value={reason} onChange={(e) => setReason(e.currentTarget.value)} autosize minRows={2} maxLength={500} />
            <TextInput label="Approval reference (needed if it makes any check weaker)" value={approval} onChange={(e) => setApproval(e.currentTarget.value)} />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setBack(null)}>
                Cancel
              </Button>
              <Button
                loading={busy}
                disabled={!reason.trim()}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await api.post("/policy/rollback", { version: back, reason: reason.trim(), approval_ref: approval.trim() || null });
                    notifyOk(review ? "Sent for approval." : "Done. History is kept.");
                    setBack(null);
                    setReason("");
                    setApproval("");
                    await refresh();
                  } catch (e) {
                    notifyError(e);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                {review ? "Send for approval" : "Go back"}
              </Button>
            </Group>
          </Stack>
        </Modal>
      )}
    </Section>
  );
}

const bytes = (n: number) => (n < 1_000_000 ? `${Math.max(1, Math.round(n / 1000))} KB` : `${(n / 1_000_000).toFixed(1)} MB`);

/** The company's own written policy. Kept for people to read; Captain enforces the rules above. */
function PolicyDocuments({ canEdit }: { canEdit: boolean }) {
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["policy-documents"], queryFn: () => api.get<PolicyDocument[]>("/policy/documents"), retry: false });
  const [busy, setBusy] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: ["policy-documents"] });
  const docs = q.data ?? [];
  return (
    <Section
      flush
      title="Your policy document"
      description="Your company's written AI policy, kept here for people to read. Captain does not read it: the rules above are what it enforces."
      actions={
        canEdit && (
          <FileButton
            accept=".pdf,.docx,.txt,.md"
            onChange={async (f) => {
              if (!f) return;
              setBusy(true);
              try {
                await api.upload(`/policy/documents?filename=${encodeURIComponent(f.name)}`, f);
                notifyOk("Document uploaded");
                await refresh();
              } catch (e) {
                notifyError(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            {(props) => (
              <Button {...props} size="xs" loading={busy} leftSection={<IconUpload size={14} />}>
                {docs.length ? "Upload a new version" : "Upload a document"}
              </Button>
            )}
          </FileButton>
        )
      }
    >
      <QueryState isLoading={q.isLoading} error={q.error}>
        {docs.length === 0 ? (
          <EmptyState title="No policy document yet" icon={IconFileText}>
            {canEdit ? "Upload your policy as a PDF, Word, text or Markdown file (up to 10 MB)." : "Your org admin has not uploaded one."}
          </EmptyState>
        ) : (
          <Table>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Version</Table.Th>
                <Table.Th>File</Table.Th>
                <Table.Th>Uploaded</Table.Th>
                <Table.Th w={160}><VisuallyHidden>Actions</VisuallyHidden></Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {docs.map((d, n) => (
                <Table.Tr key={d.id}>
                  <Table.Td>
                    v{d.version} {n === 0 && <StatusBadge tone="good" size="sm">Current</StatusBadge>}
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{d.filename}</Text>
                    <Text fz={12} c="dimmed">
                      {bytes(d.size)}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Text size="sm">{when(d.uploaded_at)}</Text>
                    <Text fz={12} c="dimmed">
                      {d.uploaded_by}
                    </Text>
                  </Table.Td>
                  <Table.Td>
                    <Group gap={4} justify="flex-end" wrap="nowrap">
                      <Button size="compact-xs" variant="default" leftSection={<IconDownload size={12} />} onClick={() => download(`/policy/documents/${d.id}`, d.filename).catch(notifyError)}>
                        Download
                      </Button>
                      {canEdit && (
                        <Button
                          size="compact-xs"
                          variant="subtle"
                          color="red"
                          onClick={async () => {
                            try {
                              await api.del(`/policy/documents/${d.id}`);
                              await refresh();
                            } catch (e) {
                              notifyError(e);
                            }
                          }}
                        >
                          Remove
                        </Button>
                      )}
                    </Group>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        )}
      </QueryState>
    </Section>
  );
}

/** "Would this be allowed?" in three choices. The rest comes from the AI use itself. */
function TryRequest({ hasRules }: { hasRules: boolean }) {
  const me = useMe().data;
  const register = useQuery({ queryKey: ["register"], queryFn: () => api.get<RegisterEntry[]>("/register"), retry: false });
  const registry = useQuery({ queryKey: ["registry", "model"], queryFn: () => api.get<{ alias: string }[]>("/registry/model"), retry: false });
  const people = useQuery({ queryKey: ["users"], queryFn: () => api.get<UserView[]>("/users"), enabled: hasRules && can(me, "keys:read") });
  const [useId, setUseId] = useState<string | null>(null);
  const [asked, setAsked] = useState<string | null>(null); // "model:x" or "tool:y"
  const [contents, setContents] = useState<string[]>([]);
  const [personId, setPersonId] = useState<string | null>(null);
  const [channel, setChannel] = useState("API");

  const uses = (register.data ?? []).filter((r) => r.active);
  const use = uses.find((r) => r.id === useId) ?? uses[0];
  const models = [...new Set([...(use?.allowed_models ?? []), ...(registry.data ?? []).map((m) => m.alias)])].filter(Boolean);
  const tools = use?.allowed_tools ?? [];
  const chosen = asked ?? (models[0] ? `model:${models[0]}` : null);

  const sim = useMutation({
    mutationFn: () => {
      const at = chosen!.indexOf(":");
      const isTool = chosen!.slice(0, at) === "tool";
      const name = chosen!.slice(at + 1);
      const person = people.data?.find((u) => u.id === personId);
      return api.post<SimulationResult>("/policy/simulate", {
        tier: use!.risk_tier,
        autonomy: use!.autonomy,
        channel,
        action: isTool ? "TOOL_CALL" : "MODEL_CALL",
        model: isTool ? null : name,
        tool: isTool ? name : null,
        tool_impact: null,
        allowed_models: use!.allowed_models,
        allowed_tools: use!.allowed_tools,
        high_risk: use!.eu_ai_act_high_risk,
        findings: contents.map((type) => ({ type, score: 0.9 })),
        roles: (person?.roles ?? []).slice(0, 10),
        person_attributes: person?.attributes ?? {},
        system_attributes: use!.attributes ?? {},
      });
    },
    onError: notifyError,
  });
  // An old answer must not sit beside new choices.
  const change =
    <T,>(set: (v: T) => void) =>
    (v: T) => {
      set(v);
      sim.reset();
    };

  return (
    <Section title="Try a request" description="Would Captain allow it? Nothing is sent to an AI, charged or recorded.">
      <QueryState isLoading={register.isLoading} error={register.error}>
        {!use ? (
          <EmptyState title="Add an AI use first" icon={IconListCheck}>
            Then you can try a request against its rules here.
          </EmptyState>
        ) : (
          <>
            <SimpleGrid cols={{ base: 1, md: 3 }} spacing="md">
              <Select
                label="AI use"
                data={uses.map((r) => ({ value: r.id, label: r.name }))}
                value={use.id}
                onChange={change((v: string | null) => {
                  setUseId(v);
                  setAsked(null);
                })}
                allowDeselect={false}
                searchable
              />
              <Select
                label={tools.length ? "Model or tool asked for" : "Model asked for"}
                data={[
                  { group: "Models", items: models.map((m) => ({ value: `model:${m}`, label: m })) },
                  ...(tools.length ? [{ group: "Tools", items: tools.map((t) => ({ value: `tool:${t}`, label: t })) }] : []),
                ]}
                value={chosen}
                onChange={change(setAsked)}
                placeholder="Add a model on Models & tools first"
                allowDeselect={false}
                searchable
              />
              <MultiSelect
                label="What is in the message?"
                placeholder={contents.length ? undefined : "An ordinary work message"}
                data={CONTENTS}
                value={contents}
                onChange={change(setContents)}
              />
              {hasRules && (
                <>
                  <Select
                    label="Who is asking?"
                    description="For your company's extra rules"
                    data={(people.data ?? []).filter((u) => u.active).map((u) => ({ value: u.id, label: u.name }))}
                    value={personId}
                    onChange={change(setPersonId)}
                    placeholder="Anyone"
                    searchable
                    clearable
                  />
                  <Select
                    label="Where from?"
                    description="How the request arrives"
                    data={CHANNELS}
                    value={channel}
                    onChange={change((v: string | null) => setChannel(v ?? "API"))}
                    allowDeselect={false}
                  />
                </>
              )}
            </SimpleGrid>
            <Group mt="lg">
              <Button leftSection={<IconFlask size={16} />} onClick={() => sim.mutate()} loading={sim.isPending} disabled={!chosen}>
                Check
              </Button>
            </Group>
          </>
        )}
      </QueryState>
      {sim.data && (
        <Box mt="lg" p={16} style={{ background: C.subtle, border: `1px solid ${C.line}`, borderRadius: 10 }}>
          <Group gap="sm" mb={8} wrap="wrap">
            <DecisionBadge value={sim.data.decision} />
            <Code>{sim.data.reason_code}</Code>
          </Group>
          <Text size="sm" c={C.body}>
            {sim.data.explanation}
          </Text>
        </Box>
      )}
    </Section>
  );
}
