// Ctrl K (⌘K on a Mac): one box to find a page, a person, a Captain key or an AI system,
// or to start a common task. Results come from data the console already loads.
import { Box, Group, Kbd, Modal, ScrollArea, Text, TextInput, UnstyledButton } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import {
  IconBook2,
  IconCash,
  IconCornerDownLeft,
  IconKey,
  IconLock,
  IconSearch,
  IconUserPlus,
  IconX,
  type Icon,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";

import { api, type KeyView, type Me, type RegisterEntry, type UserView } from "../api";
import { ago } from "../format";
import { C } from "../theme";
import { EmptyState, IconTile, initials } from "./ui";

interface Result {
  id: string;
  group: string;
  label: string;
  sub?: string;
  to: string;
  icon?: Icon;
  person?: boolean;
}

const ACTIONS: { label: string; sub: string; to: string; icon: Icon; needs: string }[] = [
  // ?new=1 opens the page's form straight away (useNewFromAddress).
  { label: "Set a budget", sub: "Opens the form on Budgets", to: "/budgets?new=1", icon: IconCash, needs: "budget:write" },
  { label: "Add a person", sub: "Opens the form on Users", to: "/users?new=1", icon: IconUserPlus, needs: "users:write" },
  { label: "Issue a Captain key", sub: "Opens the form on Captain keys", to: "/keys?new=1", icon: IconKey, needs: "keys:write" },
  { label: "Add an AI provider key", sub: "Opens the form on AI keys", to: "/ai-keys?new=1", icon: IconLock, needs: "aikeys:write" },
  { label: "Register an AI system", sub: "Opens the form on AI Register", to: "/register?new=1", icon: IconBook2, needs: "register:write" },
];

/** The first match of `q` in `text`, in bold. */
function marked(text: string, q: string): ReactNode {
  const i = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (i < 0) return text;
  return (
    <>
      {text.slice(0, i)}
      <strong style={{ fontWeight: 700 }}>{text.slice(i, i + q.length)}</strong>
      {text.slice(i + q.length)}
    </>
  );
}

export function CommandSearch({
  opened,
  onClose,
  me,
  pages,
  company,
}: {
  opened: boolean;
  onClose: () => void;
  me: Me;
  pages: { path: string; label: string; icon: Icon }[];
  company: string;
}) {
  const nav = useNavigate();
  const phone = useMediaQuery("(max-width: 40em)");
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);
  const can = (p: string) => me.permissions.includes(p);
  const users = useQuery({ queryKey: ["users"], queryFn: () => api.get<UserView[]>("/users"), enabled: opened && can("keys:read") });
  const keys = useQuery({ queryKey: ["keys"], queryFn: () => api.get<KeyView[]>("/keys"), enabled: opened && can("keys:read") });
  const reg = useQuery({ queryKey: ["register"], queryFn: () => api.get<RegisterEntry[]>("/register"), enabled: opened && can("register:read") });

  useEffect(() => {
    if (opened) {
      setQ("");
      setActive(0);
    }
  }, [opened]);

  const results = useMemo(() => {
    const has = (p: string) => me.permissions.includes(p);
    const term = q.trim().toLowerCase();
    const hit = (...xs: (string | null | undefined)[]) => !term || xs.some((x) => x?.toLowerCase().includes(term));
    const out: Result[] = [];
    const add = (group: string, rows: Result[], max: number) => out.push(...rows.slice(0, max).map((r) => ({ ...r, group })));
    add(
      "Pages",
      pages.filter((p) => hit(p.label)).map((p) => ({ id: `page:${p.path}`, group: "", label: p.label, to: p.path, icon: p.icon })),
      term ? 5 : 6,
    );
    if (term) {
      add(
        "People",
        (users.data ?? [])
          .filter((u) => hit(u.name, u.email, u.id, u.team))
          .map((u) => ({
            id: `user:${u.id}`,
            group: "",
            label: u.name || u.email,
            sub: [u.team, u.email, u.active ? null : "Inactive"].filter(Boolean).join(" · "),
            to: `/users?q=${encodeURIComponent(u.email || u.id)}`,
            person: true,
          })),
        5,
      );
      add(
        "Captain keys",
        (keys.data ?? [])
          .filter((k) => hit(k.label, k.key_id, k.principal_id))
          .map((k) => ({
            id: `key:${k.key_id}`,
            group: "",
            label: k.label || k.key_id,
            sub: `${k.principal_id} · ${k.status.toLowerCase()}${k.last_used_at ? ` · used ${ago(k.last_used_at).toLowerCase()}` : ""}`,
            to: `/keys?q=${encodeURIComponent(k.label || k.key_id)}`,
            icon: IconKey,
          })),
        4,
      );
      add(
        "AI systems",
        (reg.data ?? [])
          .filter((r) => hit(r.name, r.id, r.purpose, r.owner_id))
          .map((r) => ({ id: `reg:${r.id}`, group: "", label: r.name, sub: `${r.id} · ${r.purpose}`, to: `/register?q=${encodeURIComponent(r.id)}`, icon: IconBook2 })),
        4,
      );
    }
    add(
      "Actions",
      ACTIONS.filter((a) => has(a.needs) && hit(a.label, a.sub)).map((a) => ({ id: `act:${a.label}`, group: "", label: a.label, sub: a.sub, to: a.to, icon: a.icon })),
      4,
    );
    return out;
  }, [q, pages, users.data, keys.data, reg.data, me]);

  useEffect(() => setActive(0), [q]);
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const go = (r: Result | undefined) => {
    if (!r) return;
    onClose();
    nav(r.to);
  };

  const groups = [...new Set(results.map((r) => r.group))];
  return (
    <Modal
      opened={opened}
      onClose={onClose}
      withCloseButton={false}
      padding={0}
      size={640}
      yOffset="10vh"
      fullScreen={!!phone}
      transitionProps={{ transition: "pop", duration: 120 }}
      aria-label="Search Captain"
    >
      <Box style={{ display: "flex", flexDirection: "column", ...(phone ? { height: "100dvh" } : { maxHeight: "70vh" }) }}>
        <Group gap={10} px={16} h={60} wrap="nowrap" style={{ borderBottom: `1px solid ${C.line}`, flex: "none" }}>
          <IconSearch size={20} stroke={1.8} color={C.accent} aria-hidden />
          <TextInput
            data-autofocus
            variant="unstyled"
            aria-label="Search Captain"
            placeholder="Search people, keys, AI systems, pages and actions"
            value={q}
            onChange={(e) => setQ(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((a) => Math.min(results.length - 1, a + 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((a) => Math.max(0, a - 1));
              } else if (e.key === "Enter") {
                e.preventDefault();
                go(results[active]);
              }
            }}
            style={{ flex: 1 }}
            styles={{ input: { fontSize: 16, height: 44 } }}
          />
          <UnstyledButton onClick={onClose} aria-label="Close search" style={{ display: "inline-flex", padding: phone ? 6 : 0, color: C.secondary }}>
            {phone ? <IconX size={20} stroke={1.8} aria-hidden /> : <Kbd size="xs">Esc</Kbd>}
          </UnstyledButton>
        </Group>
        <ScrollArea type="auto" style={{ flex: 1 }} viewportRef={listRef}>
          <Box role="listbox" aria-label="Results" px={8} pb={8}>
            {results.length === 0 ? (
              <EmptyState title="No matches" icon={IconSearch}>
                Try a name, an email address, a key label or an AI system id.
              </EmptyState>
            ) : (
              groups.map((g) => (
                <Box key={g}>
                  <Text className="cp-overline" px={12} pt={12} pb={6}>
                    {g}
                  </Text>
                  {results.map((r, i) =>
                    r.group !== g ? null : (
                      <UnstyledButton
                        key={r.id}
                        role="option"
                        aria-selected={i === active}
                        data-index={i}
                        onMouseMove={() => setActive(i)}
                        onClick={() => go(r)}
                        style={{
                          display: "flex",
                          alignItems: "center",
                          gap: 12,
                          width: "100%",
                          minHeight: 48,
                          padding: "6px 12px",
                          borderRadius: 10,
                          background: i === active ? C.accentSoft : undefined,
                        }}
                      >
                        {r.person ? (
                          <span className="cp-avatar" style={{ background: i === active ? "#fff" : C.accentSoft }}>
                            {initials(r.label)}
                          </span>
                        ) : (
                          r.icon && <IconTile icon={r.icon} />
                        )}
                        <Box style={{ flex: 1, minWidth: 0 }}>
                          <Text size="sm" fw={500} c={C.heading} truncate>
                            {marked(r.label, q.trim())}
                          </Text>
                          {r.sub && (
                            <Text fz={12} c="dimmed" truncate>
                              {r.sub}
                            </Text>
                          )}
                        </Box>
                        {i === active && <IconCornerDownLeft size={16} color={C.accentHover} aria-hidden />}
                      </UnstyledButton>
                    ),
                  )}
                </Box>
              ))
            )}
          </Box>
        </ScrollArea>
        <Group justify="space-between" px={16} h={44} gap={12} wrap="nowrap" style={{ borderTop: `1px solid ${C.line}`, background: C.subtle, flex: "none" }}>
          <Group gap={14} wrap="nowrap" fz={12} c="dimmed" visibleFrom="sm">
            <Group gap={4} wrap="nowrap">
              <Kbd size="xs">↑</Kbd>
              <Kbd size="xs">↓</Kbd>
              <Text span fz={12} c="dimmed">to move</Text>
            </Group>
            <Group gap={4} wrap="nowrap">
              <Kbd size="xs">Enter</Kbd>
              <Text span fz={12} c="dimmed">to open</Text>
            </Group>
          </Group>
          <Text fz={12} c="dimmed" truncate>
            Searching {company}
          </Text>
        </Group>
      </Box>
    </Modal>
  );
}
