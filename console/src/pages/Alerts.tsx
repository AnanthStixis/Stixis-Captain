import { Anchor, Box, Collapse, Group, Stack, Text, Tooltip } from "@mantine/core";
import { useDisclosure } from "@mantine/hooks";
import {
  IconAlertOctagon,
  IconAlertTriangle,
  IconBellCheck,
  IconInfoCircle,
  IconMailCheck,
  IconMailExclamation,
  IconSearch,
  type Icon,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, type Alert } from "../api";
import { PageHeader, QueryState } from "../components/common";
import { Code, EmptyState, IconTile, matches, Pager, QuickViews, SearchBox, Section, StatusBadge, useUrlSearch } from "../components/ui";
import { ago, when } from "../format";
import { C, type Tone } from "../theme";

const SEVERITY: Record<string, { label: string; tone: Tone; icon: Icon }> = {
  CRITICAL: { label: "Urgent", tone: "crit", icon: IconAlertOctagon },
  WARNING: { label: "Needs attention", tone: "warn", icon: IconAlertTriangle },
  INFO: { label: "For information", tone: "neutral", icon: IconInfoCircle },
};
const sevOf = (a: Alert) => SEVERITY[a.severity] ?? { label: a.severity, tone: "neutral" as Tone, icon: IconInfoCircle };

type View = "all" | "CRITICAL" | "WARNING" | "INFO";
const VIEWS: { value: View; label: string }[] = [
  { value: "all", label: "All" },
  { value: "CRITICAL", label: "Urgent" },
  { value: "WARNING", label: "Needs attention" },
  { value: "INFO", label: "For information" },
];
const PAGE = 20;

export function AlertsPage() {
  const q = useQuery({ queryKey: ["alerts"], queryFn: () => api.get<Alert[]>("/alerts?limit=200") });
  const [view, setView] = useState<View>("all");
  const [search, setSearch] = useUrlSearch();
  const [page, setPage] = useState(1);
  const all = q.data ?? [];
  const rows = all.filter((a) => (view === "all" || a.severity === view) && matches(search, a.title, a.subject, a.kind, a.register_id, a.what_to_do));
  const shown = rows.slice((page - 1) * PAGE, page * PAGE);
  const reset = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setPage(1);
  };

  return (
    <>
      <PageHeader
        title="Alerts"
        description="Things that need someone's attention: budgets nearly used up, safety controls weakened, approvals waiting too long, and problems recording evidence. Each alert says what to do."
      />
      <Section
        flush
        title="All alerts"
        description={q.data ? `${all.length.toLocaleString()} in total, the newest first` : undefined}
        actions={<SearchBox label="Search alerts" placeholder="Search alerts" value={search} onChange={reset(setSearch)} />}
        footer={rows.length > PAGE && <Pager page={page} pageSize={PAGE} total={rows.length} onChange={setPage} />}
      >
        <Box px={20} py={14}>
          <QuickViews
            label="How urgent"
            value={view}
            onChange={reset(setView)}
            items={VIEWS.map((v) => ({ ...v, count: q.data ? (v.value === "all" ? all.length : all.filter((a) => a.severity === v.value).length) : null }))}
          />
        </Box>
        <Box style={{ borderTop: `1px solid ${C.lineSoft}` }}>
          <QueryState isLoading={q.isLoading} error={q.error}>
            {all.length === 0 ? (
              <EmptyState title="No alerts" icon={IconBellCheck}>
                Nothing needs attention. Budgets, approvals and evidence problems show up here when they do.
              </EmptyState>
            ) : rows.length === 0 ? (
              <EmptyState title="No alerts match" icon={IconSearch}>
                Try another word or level.
              </EmptyState>
            ) : (
              <Box>
                {shown.map((a, n) => (
                  <AlertRow key={a.id} a={a} first={n === 0} />
                ))}
              </Box>
            )}
          </QueryState>
        </Box>
      </Section>
    </>
  );
}

function AlertRow({ a, first }: { a: Alert; first: boolean }) {
  const sev = sevOf(a);
  const [open, { toggle }] = useDisclosure(false);
  const details = Object.entries(a.details ?? {});
  return (
    <Box className="cp-row" style={{ alignItems: "flex-start", gap: 14, padding: "16px 20px", ...(first ? { borderTop: 0 } : {}) }}>
      <IconTile icon={sev.icon} tone={sev.tone} size={36} />
      <Box style={{ flex: 1, minWidth: 0 }}>
        <Group justify="space-between" gap="xs" wrap="nowrap" align="flex-start">
          <Text size="sm" fw={600} c={C.heading}>
            {a.title}
          </Text>
          <Tooltip label={when(a.created_at)}>
            <Text fz={12} c="dimmed" style={{ whiteSpace: "nowrap" }}>
              {ago(a.created_at)}
            </Text>
          </Tooltip>
        </Group>
        <Text size="sm" c={C.body} mt={2}>
          {a.subject}
        </Text>
        {a.what_to_do && (
          <Text size="sm" c={C.secondary} mt={6}>
            <Text span fw={600} c={C.body}>
              What to do:{" "}
            </Text>
            {a.what_to_do}
          </Text>
        )}
        <Group gap={8} mt={10} wrap="wrap">
          <StatusBadge tone={sev.tone} size="sm">
            {sev.label}
          </StatusBadge>
          {a.delivered ? (
            <StatusBadge tone="good" icon={IconMailCheck} size="sm">
              Notified
            </StatusBadge>
          ) : (
            <StatusBadge tone="serious" icon={IconMailExclamation} size="sm">
              Not sent yet ({a.attempts} {a.attempts === 1 ? "try" : "tries"})
            </StatusBadge>
          )}
          {a.register_id && <Code>{a.register_id}</Code>}
          <Anchor component="button" type="button" fz={12} c="dimmed" onClick={toggle} aria-expanded={open}>
            {open ? "Hide technical details" : "Technical details"}
          </Anchor>
        </Group>
        <Collapse in={open}>
          <Stack gap={4} mt={10} p={12} style={{ background: C.subtle, border: `1px solid ${C.lineSoft}`, borderRadius: 8 }}>
            <Text fz={12} c={C.secondary}>
              Kind <Code>{a.kind}</Code>
            </Text>
            {details.map(([k, v]) => (
              <Text key={k} fz={12} c={C.secondary} style={{ wordBreak: "break-word" }}>
                {k}: <span className="mono">{typeof v === "object" ? JSON.stringify(v) : String(v)}</span>
              </Text>
            ))}
          </Stack>
        </Collapse>
      </Box>
    </Box>
  );
}
