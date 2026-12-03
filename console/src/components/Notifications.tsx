// The bell in the top bar: requests waiting for approval, alerts, and Captain keys that
// expire soon, newest first. "Mark all as read" is remembered in this browser only.
import { ActionIcon, Box, Button, Group, Indicator, Popover, ScrollArea, Text, UnstyledButton, VisuallyHidden } from "@mantine/core";
import {
  IconAlertTriangle,
  IconBell,
  IconCash,
  IconChecks,
  IconClock,
  IconKey,
  IconReportAnalytics,
  IconShieldExclamation,
  type Icon,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { api, type Alert, type KeyView, type Me, type Ticket } from "../api";
import { ago, day } from "../format";
import { C, type Tone } from "../theme";
import { EmptyState, IconTile, LineTabs } from "./ui";

type Kind = "approvals" | "budgets" | "system";
const KIND_LABEL: Record<Kind, string> = { approvals: "Approvals", budgets: "Budgets", system: "System" };

interface Note {
  id: string;
  at: string;
  kind: Kind;
  tone: Tone;
  icon: Icon;
  title: string;
  body: string;
  to: string;
}

const WEEK = 7 * 86_400_000;

function seenKey(me: Me) {
  return `captain.notifications.seen.${me.id}`;
}

function readSeen(me: Me): number {
  try {
    return Number(localStorage.getItem(seenKey(me)) ?? 0) || 0;
  } catch {
    return 0;
  }
}

function alertNote(a: Alert): Note {
  const kind: Kind = a.kind.startsWith("budget") ? "budgets" : a.kind.startsWith("approval") ? "approvals" : "system";
  const tone: Tone = a.severity === "CRITICAL" ? "crit" : a.severity === "WARNING" ? "warn" : "info";
  const icon = kind === "budgets" ? IconCash : a.kind.startsWith("evaluation") || a.kind.startsWith("import") ? IconReportAnalytics : tone === "crit" ? IconShieldExclamation : IconAlertTriangle;
  return {
    id: `alert:${a.id}`,
    at: a.created_at,
    kind,
    tone,
    icon,
    title: a.title || a.subject,
    body: a.title ? a.subject : a.what_to_do,
    to: "/alerts",
  };
}

export function useNotes(me: Me): { notes: Note[]; loading: boolean } {
  const has = (p: string) => me.permissions.includes(p);
  const approvalsOk = has("approval:decide") || has("audit:read");
  const approvals = useQuery({
    queryKey: ["approvals", "PENDING"],
    queryFn: () => api.get<Ticket[]>("/approvals?state=PENDING"),
    enabled: approvalsOk,
    refetchInterval: 60_000,
  });
  const alerts = useQuery({
    queryKey: ["alerts", "bell"],
    queryFn: () => api.get<Alert[]>("/alerts?limit=30"),
    enabled: has("usage:read"),
    refetchInterval: 60_000,
  });
  const keys = useQuery({ queryKey: ["keys"], queryFn: () => api.get<KeyView[]>("/keys"), enabled: has("keys:read") });

  const notes = useMemo(() => {
    const out: Note[] = [];
    for (const t of approvals.data ?? [])
      if (t.state === "PENDING")
        out.push({
          id: `approval:${t.ticket_id}`,
          at: t.created_at,
          kind: "approvals",
          tone: "warn",
          icon: IconClock,
          title: `${t.requested_by} is waiting for approval`,
          body: t.action_summary,
          to: "/approvals",
        });
    for (const a of alerts.data ?? []) out.push(alertNote(a));
    const now = Date.now();
    const soon = (keys.data ?? [])
      .filter((k) => k.status.toUpperCase() === "ACTIVE" && k.expires_at)
      .map((k) => ({ k, t: new Date(k.expires_at!).getTime() }))
      .filter(({ t }) => t > now && t - now < WEEK)
      .sort((a, b) => a.t - b.t);
    if (soon.length) {
      const first = soon[0]!;
      out.push({
        id: `keys:${soon.map((s) => s.k.key_id).join(",")}`,
        at: new Date(first.t - WEEK).toISOString(),
        kind: "system",
        tone: "neutral",
        icon: IconKey,
        title: soon.length === 1 ? "A Captain key expires this week" : `${soon.length} Captain keys expire this week`,
        body: `${first.k.label || first.k.key_id} is first, on ${day(first.k.expires_at)}.`,
        to: "/keys",
      });
    }
    return out.sort((a, b) => b.at.localeCompare(a.at));
  }, [approvals.data, alerts.data, keys.data]);
  return { notes, loading: approvals.isLoading || alerts.isLoading };
}

function NoteRow({ n, unread, onOpen }: { n: Note; unread: boolean; onOpen: () => void }) {
  return (
    <UnstyledButton component={Link} to={n.to} onClick={onOpen} className="cp-row" data-unread={unread || undefined}>
      <IconTile icon={n.icon} tone={n.tone} size={36} />
      <Box style={{ flex: 1, minWidth: 0 }}>
        <Group gap={8} wrap="nowrap" align="flex-start">
          <Text size="sm" fw={600} c={C.heading} style={{ flex: 1, minWidth: 0 }}>
            {unread && <VisuallyHidden>Unread: </VisuallyHidden>}
            {n.title}
          </Text>
          {unread && <Box aria-hidden w={8} h={8} mt={6} style={{ flex: "none", borderRadius: "50%", background: C.accent }} />}
        </Group>
        {n.body && (
          <Text fz={13} lh="18px" c={C.secondary} mt={2} lineClamp={2}>
            {n.body}
          </Text>
        )}
        <Text fz={12} c="dimmed" mt={6}>
          {ago(n.at)} · {KIND_LABEL[n.kind]}
        </Text>
      </Box>
    </UnstyledButton>
  );
}

export function NotificationsMenu({ me }: { me: Me }) {
  const [opened, setOpened] = useState(false);
  const [tab, setTab] = useState<"all" | Kind>("all");
  const [seen, setSeen] = useState(() => readSeen(me));
  const { notes } = useNotes(me);
  const isNew = (n: Note) => new Date(n.at).getTime() > seen;
  const unread = notes.filter(isNew).length;
  const shown = tab === "all" ? notes : notes.filter((n) => n.kind === tab);
  const fresh = shown.filter(isNew);
  const earlier = shown.filter((n) => !isNew(n));
  const count = (k: Kind) => notes.filter((n) => n.kind === k).length;
  const markAll = () => {
    const now = Date.now();
    setSeen(now);
    try {
      localStorage.setItem(seenKey(me), String(now));
    } catch {
      /* storage unavailable: read state lasts until the page reloads */
    }
  };
  const close = () => setOpened(false);

  return (
    <Popover
      opened={opened}
      onChange={setOpened}
      position="bottom-end"
      width={400}
      offset={8}
      middlewares={{ shift: { padding: 12 } }}
      trapFocus
      returnFocus
    >
      <Popover.Target>
        <Indicator label={unread > 9 ? "9+" : unread} size={18} color="#D92D20" offset={7} disabled={!unread} withBorder>
          <ActionIcon variant="default" size={40} aria-label={unread ? `Notifications, ${unread} new` : "Notifications"} onClick={() => setOpened((o) => !o)}>
            <IconBell size={19} stroke={1.8} />
          </ActionIcon>
        </Indicator>
      </Popover.Target>
      <Popover.Dropdown p={0} maw="calc(100vw - 24px)" style={{ overflow: "hidden" }}>
        <Group px={20} pt={14} pb={4} gap={8} wrap="nowrap">
          <Text fw={600} fz={16}>
            Notifications
          </Text>
          {unread > 0 && (
            <Text span fz={12} fw={600} px={8} py={2} style={{ borderRadius: 999, background: C.accentSoft, color: C.accentHover }}>
              {unread} new
            </Text>
          )}
          <Box style={{ flex: 1 }} />
          {unread > 0 && (
            <Button variant="subtle" size="compact-sm" leftSection={<IconChecks size={16} />} onClick={markAll}>
              Mark all as read
            </Button>
          )}
        </Group>
        <LineTabs
          label="Show"
          value={tab}
          onChange={setTab}
          style={{ paddingLeft: 20, paddingRight: 20, gap: 18 }}
          items={[
            { value: "all", label: "All", count: notes.length },
            { value: "approvals", label: "Approvals", count: count("approvals") },
            { value: "budgets", label: "Budgets", count: count("budgets") },
            { value: "system", label: "System", count: count("system") },
          ]}
        />
        <ScrollArea.Autosize mah={440} type="auto">
          {shown.length === 0 ? (
            <EmptyState title="You're all caught up" icon={IconBell}>
              New approvals, alerts and expiring keys will show here.
            </EmptyState>
          ) : (
            <>
              {fresh.length > 0 && (
                <Text className="cp-overline" px={20} pt={12} pb={6}>
                  New
                </Text>
              )}
              {fresh.map((n) => (
                <NoteRow key={n.id} n={n} unread onOpen={close} />
              ))}
              {earlier.length > 0 && (
                <Text className="cp-overline" px={20} pt={12} pb={6} style={fresh.length ? { borderTop: `1px solid ${C.lineSoft}` } : undefined}>
                  Earlier
                </Text>
              )}
              {earlier.slice(0, 20).map((n) => (
                <NoteRow key={n.id} n={n} unread={false} onOpen={close} />
              ))}
            </>
          )}
        </ScrollArea.Autosize>
        {me.permissions.includes("usage:read") && (
          <Group justify="flex-end" px={20} py={10} style={{ borderTop: `1px solid ${C.line}`, background: C.subtle }}>
            <Button component={Link} to="/alerts" onClick={close} variant="subtle" size="compact-sm">
              View all alerts
            </Button>
          </Group>
        )}
      </Popover.Dropdown>
    </Popover>
  );
}
