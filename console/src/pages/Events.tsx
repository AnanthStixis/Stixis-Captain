import { Accordion, Box, Button, Collapse, Drawer, Group, Loader, ScrollArea, Select, Stack, Table, Text, Title, Tooltip, UnstyledButton } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { IconActivity, IconChevronRight, IconDownload, IconFilterOff } from "@tabler/icons-react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import { api, type EventItem, type RegisterEntry } from "../api";
import { can, useMe } from "../App";
import { PageHeader, QueryState } from "../components/common";
import { Code, EmptyState, Pager, QuickViews, Section, StatusBadge, toneOf, Who } from "../components/ui";
import { ago, money, when } from "../format";
import { C } from "../theme";

const PAGE = 25;

// Result filter in plain words -> the decision Captain recorded.
const RESULTS = [
  { value: "ALLOW", label: "Allowed" },
  { value: "ALLOW_WITH_REDACTION", label: "Data hidden" },
  { value: "ALLOW_WITH_LIMITS", label: "With limits" },
  { value: "REQUIRE_APPROVAL", label: "Waiting for approval" },
  { value: "BLOCK", label: "Blocked" },
];

const PERIODS = [
  { value: "1", label: "Last 24 hours" },
  { value: "7", label: "Last 7 days" },
  { value: "30", label: "Last 30 days" },
  { value: "90", label: "Last 90 days" },
];

interface Principal {
  id: string;
  type: string;
  display_name: string;
}

export function OutcomeBadge({ e }: { e: Pick<EventItem, "outcome" | "outcome_tone"> }) {
  const [tone, I] = toneOf(e.outcome_tone);
  return (
    <StatusBadge tone={tone} icon={I}>
      {e.outcome}
    </StatusBadge>
  );
}

/** True when the cost is not exact. Older records have no cost_basis: their source decides. */
function costIsEstimated(e: EventItem): boolean {
  if (e.cost_micros == null) return false;
  return e.cost_basis ? e.cost_basis !== "CALCULATED" : e.usage_source !== "PROVIDER_REPORTED";
}

/** The provider or Captain could not give a cost: the stored 0 is not a zero, so show N/A. */
export const costUnavailable = (e: EventItem): boolean => e.cost_basis === "UNAVAILABLE";

function costBasisLabel(e: EventItem): string {
  const basis = e.cost_basis ?? (e.usage_source === "PROVIDER_REPORTED" ? "CALCULATED" : "ESTIMATED");
  const why = e.cost_caveats?.length ? `: ${e.cost_caveats.join(", ").replace(/_/g, " ")}` : "";
  return `${basis.toLowerCase()}${why}`;
}

const count = (n: number | null | undefined) => (n == null ? "not reported" : n.toLocaleString());

function tokensLine(e: EventItem): string | null {
  if (e.input_tokens == null) return null;
  const b = e.token_basis ?? {};
  const mark = (f: string) => (b[f] === "ESTIMATED" ? " (estimated)" : "");
  const out = b.output_tokens === "NOT_APPLICABLE" ? "n/a" : `${e.output_tokens ?? 0}${mark("output_tokens")}`;
  return `${e.input_tokens}${mark("input_tokens")} / ${out}`;
}

function detailTokensLine(e: EventItem): string | null {
  if (e.input_tokens == null) return null;
  return `cached ${count(e.cached_input_tokens)} · cache write ${count(e.cache_write_tokens)} · reasoning ${count(e.reasoning_tokens)}`;
}

function Cost({ e }: { e: EventItem }) {
  if (e.charge === "not_charged")
    return (
      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
        Not charged
      </Text>
    );
  if (costUnavailable(e))
    return (
      <Text size="sm" c="dimmed" style={{ whiteSpace: "nowrap" }}>
        N/A
      </Text>
    );
  if (e.cost_micros == null) return null;
  return (
    <Text size="sm" className="tnum" style={{ whiteSpace: "nowrap" }}>
      {money(e.cost_micros)}
      {costIsEstimated(e) && (
        <Text span fz={12} c="dimmed">
          {" "}
          est.
        </Text>
      )}
    </Text>
  );
}

export function EventsPage() {
  const me = useMe().data;
  const phone = useMediaQuery("(max-width: 40em)");
  // A dashboard figure opens this page already filtered (?days=30&decision=BLOCK).
  const [params] = useSearchParams();
  const [days, setDays] = useState(PERIODS.find((p) => p.value === params.get("days"))?.value ?? "7");
  const [decision, setDecision] = useState<string>(RESULTS.find((r) => r.value === params.get("decision"))?.value ?? "all");
  const [principal, setPrincipal] = useState<string | null>(null);
  const [system, setSystem] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<string | null>(null);

  const base = () => {
    const qs = new URLSearchParams({ days });
    if (principal) qs.set("principal_id", principal);
    if (system) qs.set("register_id", system);
    return qs;
  };
  const qs = base();
  qs.set("limit", String(PAGE));
  qs.set("offset", String((page - 1) * PAGE));
  if (decision !== "all") qs.set("decision", decision);
  const q = useQuery({
    queryKey: ["events", days, decision, principal, system, page],
    queryFn: () => api.get<{ total: number; items: EventItem[] }>(`/events?${qs}`),
  });
  // A count for each quick view, with the same filters (one row each, only the total is used).
  const counts = useQueries({
    queries: ["all", ...RESULTS.map((r) => r.value)].map((v) => {
      const c = base();
      c.set("limit", "1");
      if (v !== "all") c.set("decision", v);
      return {
        queryKey: ["events-count", days, v, principal, system],
        queryFn: () => api.get<{ total: number }>(`/events?${c}`),
      };
    }),
  });
  const principals = useQuery({ queryKey: ["principals"], queryFn: () => api.get<Principal[]>("/principals"), enabled: can(me, "keys:read") });
  const reg = useQuery({ queryKey: ["register"], queryFn: () => api.get<RegisterEntry[]>("/register"), enabled: can(me, "register:read") });
  const filtered = !!(principal || system || decision !== "all");
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setPage(1);
  };
  const csv = new URLSearchParams({ days });
  if (decision !== "all") csv.set("decision", decision);

  return (
    <>
      <PageHeader
        title="Activity"
        description="What happened with AI in your organisation: who used it, what Captain decided and why, and what it cost. The AI's answers are never stored. The text of each request is kept, masked, for 30 days: open its row to see it."
        actions={
          <Button component="a" variant="default" leftSection={<IconDownload size={16} />} download href={`/admin/v1/events.csv?${csv}`}>
            Download CSV
          </Button>
        }
      />
      <Section
        flush
        title="All activity"
        description={
          q.data
            ? `${q.data.total.toLocaleString()} ${q.data.total === 1 ? "event" : "events"} in the ${PERIODS.find((p) => p.value === days)?.label.toLowerCase()}`
            : undefined
        }
        footer={q.data && q.data.total > 0 && <Pager page={page} pageSize={PAGE} total={q.data.total} onChange={setPage} />}
      >
        <Stack gap={12} px={20} py={14}>
          <QuickViews
            label="Show"
            value={decision}
            onChange={reset(setDecision)}
            items={[{ value: "all", label: "All" }, ...RESULTS].map((r, i) => ({ ...r, count: counts[i]?.data?.total ?? null }))}
          />
          <Group gap="xs" wrap="wrap">
            <Select
              aria-label="Period"
              value={days}
              onChange={(v) => reset(setDays)(v ?? "7")}
              data={PERIODS}
              allowDeselect={false}
              w={160}
            />
            {can(me, "keys:read") && (
              <Select
                aria-label="Person or app"
                placeholder="Person or app"
                searchable
                clearable
                value={principal}
                onChange={reset(setPrincipal)}
                data={(principals.data ?? []).map((p) => ({ value: p.id, label: p.display_name && p.display_name !== p.id ? `${p.display_name} (${p.id})` : p.id }))}
                w={240}
                nothingFoundMessage="No match"
              />
            )}
            {can(me, "register:read") && (
              <Select
                aria-label="AI system"
                placeholder="AI system"
                searchable
                clearable
                value={system}
                onChange={reset(setSystem)}
                data={(reg.data ?? []).map((r) => ({ value: r.id, label: `${r.name} (${r.id})` }))}
                w={240}
                nothingFoundMessage="No match"
              />
            )}
            {filtered && (
              <Button
                variant="subtle"
                leftSection={<IconFilterOff size={16} />}
                onClick={() => {
                  setDecision("all");
                  setPrincipal(null);
                  setSystem(null);
                  setPage(1);
                }}
              >
                Clear filters
              </Button>
            )}
          </Group>
        </Stack>
        <Box style={{ borderTop: `1px solid ${C.lineSoft}` }}>
          <QueryState isLoading={q.isLoading} error={q.error}>
            {q.data?.total === 0 ? (
              <EmptyState title={filtered ? "Nothing matches these filters" : "Nothing happened in this period"} icon={IconActivity}>
                {filtered ? "Try another result, person or AI system, or a longer period." : "AI calls made through Captain show up here within seconds."}
              </EmptyState>
            ) : phone ? (
              <Box>
                {q.data?.items.map((e, n) => (
                  <Box
                    key={e.event_id}
                    className="cp-row"
                    onClick={() => e.request_id && setOpen(e.request_id)}
                    style={{ flexDirection: "column", gap: 6, cursor: e.request_id ? "pointer" : undefined, ...(n === 0 ? { borderTop: 0 } : {}) }}
                  >
                    <Group justify="space-between" gap="sm" wrap="nowrap">
                      <Who name={e.who} app={e.principal_id?.startsWith("app:")} sub={ago(e.recorded_at)} />
                      <Cost e={e} />
                    </Group>
                    <Text size="sm" c={C.body}>
                      {e.summary ?? e.headline}
                    </Text>
                    <Group gap={8}>
                      <OutcomeBadge e={e} />
                      {e.register_id && <Code>{e.register_id}</Code>}
                    </Group>
                  </Box>
                ))}
              </Box>
            ) : (
              <ScrollArea>
                <Table highlightOnHover miw={960}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th pl={20} w={120}>
                        When
                      </Table.Th>
                      <Table.Th w={220}>Who</Table.Th>
                      <Table.Th>What happened</Table.Th>
                      <Table.Th w={190}>Result</Table.Th>
                      <Table.Th w={130}>AI system</Table.Th>
                      <Table.Th ta="right" pr={20} w={110}>
                        Cost
                      </Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {q.data?.items.map((e) => (
                      <Table.Tr
                        key={e.event_id}
                        onClick={() => e.request_id && setOpen(e.request_id)}
                        style={{ cursor: e.request_id ? "pointer" : undefined }}
                      >
                        <Table.Td pl={20} style={{ whiteSpace: "nowrap" }}>
                          <Tooltip label={when(e.recorded_at)}>
                            <Text span size="sm" c={C.secondary}>
                              {ago(e.recorded_at)}
                            </Text>
                          </Tooltip>
                        </Table.Td>
                        <Table.Td maw={220}>
                          <Who name={e.who} app={e.principal_id?.startsWith("app:")} />
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm" c={C.heading}>
                            {e.summary ?? e.headline}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <OutcomeBadge e={e} />
                        </Table.Td>
                        <Table.Td>{e.register_id && <Code>{e.register_id}</Code>}</Table.Td>
                        <Table.Td ta="right" pr={20}>
                          <Cost e={e} />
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
      <RequestDrawer id={open} onClose={() => setOpen(null)} />
    </>
  );
}

function RequestDrawer({ id, onClose }: { id: string | null; onClose: () => void }) {
  const q = useQuery({ queryKey: ["request", id], queryFn: () => api.get<{ events: EventItem[] }>(`/requests/${id}`), enabled: !!id });
  return (
    <Drawer opened={!!id} onClose={onClose} title="What happened with this request" position="right" size="lg">
      <QueryState isLoading={q.isLoading} error={q.error}>
        <Stack gap="md">
          {q.data?.events.map((e) => (
            <Box key={e.event_id} p={16} style={{ border: `1px solid ${C.line}`, borderRadius: 12 }}>
              <Stack gap={8}>
                <Group justify="space-between" wrap="nowrap" align="flex-start">
                  <Title order={4} fz={15} lh="22px">
                    {e.headline}
                  </Title>
                  <OutcomeBadge e={e} />
                </Group>
                {e.why && <Text size="sm">{e.why}</Text>}
                <Text fz={12} c="dimmed">
                  {when(e.recorded_at)} · {e.category}
                  {costUnavailable(e) ? " · cost N/A" : e.cost_micros != null ? ` · ${money(e.cost_micros)}` : ""}
                </Text>
                <TechnicalDetails e={e} />
              </Stack>
            </Box>
          ))}
          {id && <SentText key={id} id={id} />}
          <Text fz={12} c="dimmed">
            Request <Code>{id}</Code>
          </Text>
        </Stack>
      </QueryState>
    </Drawer>
  );
}

/** What a request sent, masked. Fetched only on the button: each read is recorded. */
function SentText({ id }: { id: string }) {
  const me = useMe().data;
  const [shown, setShown] = useState(false);
  const q = useQuery({
    queryKey: ["request-input", id],
    queryFn: () => api.get<{ text: string; expires_at: string }>(`/requests/${id}/input`),
    enabled: shown,
    retry: false,
  });
  if (!can(me, "content:read") || !me?.roles.some((r) => r === "org-admin" || r === "admin")) return null;
  return (
    <Box p={16} style={{ border: `1px solid ${C.line}`, borderRadius: 12 }}>
      <Title order={4} fz={15} lh="22px" mb={8}>
        What was sent
      </Title>
      {!shown ? (
        <Button size="xs" variant="default" onClick={() => setShown(true)}>
          Show the text
        </Button>
      ) : q.isLoading ? (
        <Loader size="sm" />
      ) : q.error ? (
        <Text size="sm" c="dimmed">
          {q.error.message}
        </Text>
      ) : (
        <Stack gap={6}>
          <Box p={10} style={{ background: C.subtle, borderRadius: 8, maxHeight: 280, overflow: "auto" }}>
            <Text size="sm" style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
              {q.data?.text}
            </Text>
          </Box>
          <Text fz={12} c="dimmed">
            Passwords and personal data that Captain detected are masked. Deleted on {q.data && when(q.data.expires_at)}. Reading it
            is recorded in the audit trail.
          </Text>
        </Stack>
      )}
    </Box>
  );
}

// The raw evidence, for administrators and auditors. Collapsed by default. `compact` is a
// quiet text toggle for table rows, where a boxed accordion on every row is too heavy.
export function TechnicalDetails({ e, compact }: { e: EventItem; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  const detected = typeof e.details?.detected === "string" ? e.details.detected : null;
  const d = e.details ?? {};
  const purposeCheck =
    typeof d.purpose_label === "string"
      ? `${d.purpose_label} (${d.purpose_confidence}) · mode ${d.purpose_mode} · would decide ${d.purpose_would_decide}`
      : null;
  const rows = (
    [
      ["Event type", e.event_type],
      ["Decision", e.decision],
      ["Reason code", e.reason_code],
      ["Who (id)", e.principal_id],
      ["AI system", e.register_id],
      ["Model / tool", e.model ?? e.tool],
      ["Channel / coverage", `${e.channel ?? ""} / ${e.coverage ?? ""}`],
      ["Found in the request", detected],
      ["Purpose check", purposeCheck],
      ["Policy", e.policy_version],
      ["Risk", e.risk_level ? `${e.risk_level} (${e.risk_score})` : null],
      ["Tokens in / out", tokensLine(e)],
      ["Cache and reasoning tokens", detailTokensLine(e)],
      ["Cost", costUnavailable(e) ? "N/A (not reported)" : e.cost_micros != null ? `${money(e.cost_micros)} (${costBasisLabel(e)})` : null],
      ["How it ended", e.usage_outcome ?? null],
      ["Latency", e.latency_ms != null ? `${e.latency_ms} ms` : null],
      ["Evidence record", `${e.partition} #${e.seq}${e.anchor_id ? ` · anchored ${e.anchor_id}` : " · not yet anchored"}`],
    ] as [string, string | null][]
  ).filter(([, v]) => v && v !== " / ");
  const table = (
    <Table>
      <Table.Tbody>
        {rows.map(([k, v]) => (
          <Table.Tr key={k}>
            <Table.Td c="dimmed" w={170}>
              {k}
            </Table.Td>
            <Table.Td style={{ wordBreak: "break-word" }}>{v}</Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  );
  if (compact)
    return (
      <Box mt={4}>
        <UnstyledButton
          onClick={() => setOpen((o) => !o)}
          aria-expanded={open}
          style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, fontWeight: 500, color: C.secondary }}
        >
          <IconChevronRight size={14} aria-hidden style={{ transform: open ? "rotate(90deg)" : undefined, transition: "transform 120ms ease" }} />
          Technical details
        </UnstyledButton>
        <Collapse in={open}>
          <Box mt={6} style={{ border: `1px solid ${C.lineSoft}`, borderRadius: 8, overflow: "hidden" }}>
            {table}
          </Box>
        </Collapse>
      </Box>
    );
  return (
    <Accordion variant="contained" chevronPosition="left" radius="md">
      <Accordion.Item value="tech">
        <Accordion.Control>
          <Text size="sm">Technical details</Text>
        </Accordion.Control>
        <Accordion.Panel>{table}</Accordion.Panel>
      </Accordion.Item>
    </Accordion>
  );
}
