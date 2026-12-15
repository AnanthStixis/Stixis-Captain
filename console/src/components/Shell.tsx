// The frame around every page: a grouped side menu (always open from 1100 px, a drawer
// below that), and a top bar with search (Ctrl K), help, notifications and the user menu.
import {
  ActionIcon,
  AppShell,
  Box,
  Burger,
  Button,
  Group,
  Kbd,
  Divider,
  Menu,
  ScrollArea,
  Stack,
  Text,
  Tooltip,
  UnstyledButton,
} from "@mantine/core";
import { useDisclosure, useHotkeys, useMediaQuery, useOs } from "@mantine/hooks";
import {
  IconChevronRight,
  IconHelp,
  IconLayoutSidebarLeftCollapse,
  IconLayoutSidebarLeftExpand,
  IconListCheck,
  IconLogout,
  IconPlugConnected,
  IconSearch,
  type Icon,
} from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { api, type Me, type Organization } from "../api";
import { C } from "../theme";
import { CommandSearch } from "./CommandSearch";
import { NotificationsMenu } from "./Notifications";
import { useReadiness } from "./SetupSteps";
import { initials, Meter } from "./ui";

export interface ShellItem {
  path: string;
  label: string;
  icon: Icon;
  group: string;
  count?: number | null;
}

/** Menu groups, in order. The first has no heading. */
export const GROUPS: { key: string; label: string | null }[] = [
  { key: "main", label: null },
  { key: "governance", label: "Governance" },
  { key: "inventory", label: "Inventory" },
  { key: "access", label: "Access" },
  { key: "reports", label: "Reports" },
  { key: "company", label: "Company" },
];

export function Logo({ size = 32 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden style={{ flex: "none" }}>
      <rect width="32" height="32" rx="10" fill={C.accent} />
      <path d="M16 6.5l8 2.7v6.3c0 5.3-3.5 8.8-8 10.6c-4.5-1.8-8-5.3-8-10.6V9.2z" fill={C.lime} />
    </svg>
  );
}

function NavItem({ item, active, rail, onClick }: { item: ShellItem; active: boolean; rail: boolean; onClick: () => void }) {
  const I = item.icon;
  const link = (
    <UnstyledButton
      component={Link}
      to={item.path}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      aria-label={rail ? item.label : undefined}
      className="cp-nav-item"
      data-active={active || undefined}
      data-rail={rail || undefined}
    >
      <I size={rail ? 21 : 18} stroke={1.8} aria-hidden style={{ flex: "none" }} />
      {!rail && <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{item.label}</span>}
      {!!item.count && (
        <span className="cp-nav-count tnum" aria-label={`${item.count} waiting`}>
          {item.count > 99 ? "99+" : item.count}
        </span>
      )}
    </UnstyledButton>
  );
  return rail ? (
    <Tooltip label={item.label} position="right" withArrow>
      {link}
    </Tooltip>
  ) : (
    link
  );
}

/** "Finish setup: 4 of 8 done" while the company is not ready yet. */
function SetupCard({ onOpen }: { onOpen: () => void }) {
  const ready = useReadiness();
  const org = useQuery({ queryKey: ["organization"], queryFn: () => api.get<Organization>("/organization") });
  const steps = [...(ready.data?.steps ?? []).map((s) => s.done), ...(org.data?.checklist_items ?? []).map((i) => i.done)];
  if (!ready.data || !org.data || steps.every(Boolean)) return null;
  const done = steps.filter(Boolean).length;
  return (
    <Box m={12} p={14} style={{ border: "1px solid rgba(255,255,255,0.14)", borderRadius: 12, background: "rgba(255,255,255,0.07)" }}>
      <Group justify="space-between" gap={6} wrap="nowrap">
        <Text size="sm" fw={600} c="#fff">
          Finish setup
        </Text>
        <Text fz={12} c="#9FC4BC" className="tnum">
          {done} of {steps.length}
        </Text>
      </Group>
      <Meter value={(done / steps.length) * 100} warnAt={101} label={`Setup ${done} of ${steps.length} steps done`} height={6} />
      <Button component={Link} to="/setup" onClick={onOpen} size="xs" className="cp-lime-button" fullWidth mt={12} rightSection={<IconChevronRight size={14} />}>
        Continue setup
      </Button>
    </Box>
  );
}

export function Shell({
  me,
  roleLabel,
  stixis,
  items,
  canSetup,
  onSignOut,
  children,
}: {
  me: Me;
  roleLabel: string;
  stixis: boolean;
  items: ShellItem[];
  canSetup: boolean;
  onSignOut: () => void;
  children: ReactNode;
}) {
  const [opened, { toggle, close }] = useDisclosure();
  const [searching, setSearching] = useState(false);
  // The menu can shrink to icons on a wide screen; the choice is kept in this browser.
  const [slim, setSlim] = useState(() => {
    try {
      return localStorage.getItem("captain.menu.slim") === "1";
    } catch {
      return false;
    }
  });
  const wide = useMediaQuery("(min-width: 75em)", true);
  const rail = slim && !!wide;
  const toggleSlim = () => {
    setSlim(!slim);
    try {
      localStorage.setItem("captain.menu.slim", slim ? "0" : "1");
    } catch {
      /* storage unavailable: the choice lasts until the page reloads */
    }
  };
  const loc = useLocation();
  const nav = useNavigate();
  const os = useOs();
  const mod = os === "macos" || os === "ios" ? "⌘" : "Ctrl";
  useHotkeys([["mod+K", () => setSearching(true)]], []);
  const org = useQuery({ queryKey: ["organization"], queryFn: () => api.get<Organization>("/organization"), enabled: !stixis });
  const company = stixis ? "Stixis" : org.data?.company_name || "Your company";
  const has = (p: string) => items.some((i) => i.path === p);
  const isActive = (p: string) => (p === "/" ? loc.pathname === "/" : loc.pathname === p || loc.pathname.startsWith(`${p}/`));

  return (
    <AppShell
      layout="alt"
      header={{ height: 72 }}
      navbar={{ width: rail ? 84 : 280, breakpoint: "lg", collapsed: { mobile: !opened } }}
      padding={0}
      styles={{
        main: { background: C.page },
        header: { borderBottom: `1px solid ${C.line}` },
        navbar: { background: C.nav, borderRight: "none", color: "#D3E8E3" },
      }}
    >
      <AppShell.Header>
        <Group h="100%" px={{ base: 12, sm: 24 }} gap="sm" wrap="nowrap">
          <Burger opened={opened} onClick={toggle} hiddenFrom="lg" size="sm" aria-label={opened ? "Close menu" : "Open menu"} />
          <Tooltip label={slim ? "Show menu labels" : "Shrink menu to icons"} withArrow>
            <ActionIcon variant="default" size={40} visibleFrom="lg" aria-label={slim ? "Show menu labels" : "Shrink menu to icons"} aria-pressed={slim} onClick={toggleSlim}>
              {slim ? <IconLayoutSidebarLeftExpand size={19} stroke={1.8} /> : <IconLayoutSidebarLeftCollapse size={19} stroke={1.8} />}
            </ActionIcon>
          </Tooltip>
          <Group gap={8} hiddenFrom="lg" wrap="nowrap" visibleFrom="xs">
            <Logo size={28} />
            <Text fw={600}>Captain</Text>
          </Group>
          <UnstyledButton
            onClick={() => setSearching(true)}
            aria-label="Search"
            visibleFrom="sm"
            className="cp-search-trigger"
            style={{ flex: "1 1 auto", maxWidth: 520 }}
          >
            <IconSearch size={18} stroke={1.8} aria-hidden style={{ color: C.muted, flex: "none" }} />
            <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              Search people, keys, AI systems and pages
            </span>
            <Kbd size="xs">{mod} K</Kbd>
          </UnstyledButton>
          <Box style={{ flex: 1 }} />
          <ActionIcon variant="default" size={40} hiddenFrom="sm" aria-label="Search" onClick={() => setSearching(true)}>
            <IconSearch size={18} stroke={1.8} />
          </ActionIcon>
          {(canSetup || has("/connect")) && (
            <Menu position="bottom-end" width={240}>
              <Menu.Target>
                <ActionIcon variant="default" size={40} aria-label="Help">
                  <IconHelp size={19} stroke={1.8} />
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                <Menu.Label>Help</Menu.Label>
                {canSetup && (
                  <Menu.Item leftSection={<IconListCheck size={16} />} onClick={() => nav("/setup")}>
                    Setup checklist
                  </Menu.Item>
                )}
                {has("/connect") && (
                  <Menu.Item leftSection={<IconPlugConnected size={16} />} onClick={() => nav("/connect")}>
                    Connect your tools
                  </Menu.Item>
                )}
                <Menu.Divider />
                <Menu.Item leftSection={<IconSearch size={16} />} rightSection={<Kbd size="xs">{mod} K</Kbd>} onClick={() => setSearching(true)}>
                  Search
                </Menu.Item>
              </Menu.Dropdown>
            </Menu>
          )}
          <NotificationsMenu me={me} />
          <Menu position="bottom-end" width={260}>
            <Menu.Target>
              <UnstyledButton aria-label={`Account: ${me.id}`} className="cp-user">
                <span className="cp-avatar">{initials(me.id)}</span>
                <Box visibleFrom="md" miw={0} maw={180}>
                  <Text size="sm" fw={600} truncate lh="18px">
                    {me.id}
                  </Text>
                  <Text fz={12} c="dimmed" truncate lh="16px">
                    {roleLabel}
                  </Text>
                </Box>
              </UnstyledButton>
            </Menu.Target>
            <Menu.Dropdown>
              <Box px={12} py={8}>
                <Text size="sm" fw={600} truncate>
                  {me.id}
                </Text>
                <Text fz={12} c="dimmed">
                  {roleLabel} · {company}
                </Text>
              </Box>
              <Menu.Divider />
              <Menu.Item leftSection={<IconLogout size={16} />} onClick={onSignOut}>
                Sign out
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
        </Group>
      </AppShell.Header>

      <AppShell.Navbar>
        <Group h={72} px={rail ? 0 : 20} gap={10} wrap="nowrap" justify={rail ? "center" : undefined} style={{ flex: "none" }}>
          <Logo size={rail ? 38 : 32} />
          {!rail && (
            <Text fz={19} fw={800} c="#fff" style={{ letterSpacing: "-0.01em", fontFamily: "var(--mantine-font-family-headings)" }}>
              Captain
            </Text>
          )}
          {!rail && <Box style={{ flex: 1 }} />}
          <Burger opened={opened} onClick={close} hiddenFrom="lg" size="sm" color="#fff" aria-label="Close menu" />
        </Group>
        <Group mx={rail ? "auto" : 12} mb={4} p={rail ? 0 : 10} gap={10} wrap="nowrap" style={{ border: rail ? "none" : "1px solid rgba(255,255,255,0.14)", background: rail ? undefined : "rgba(255,255,255,0.07)", borderRadius: 12, flex: "none" }} title={rail ? company : undefined}>
          <span className="cp-avatar" style={{ borderRadius: 8, background: stixis ? "#F8EEFC" : C.accentSoft, color: stixis ? "#862E9C" : C.accentHover }}>
            {initials(company)}
          </span>
          {!rail && <Box miw={0}>
            <Text size="sm" fw={600} truncate lh="18px" c="#fff">
              {company}
            </Text>
            <Text fz={12} c="#9FC4BC" lh="16px">
              {stixis ? "Platform console" : "Company console"}
            </Text>
          </Box>}
        </Group>
        <AppShell.Section grow component={ScrollArea} px={rail ? 0 : 12} pb={8}>
          <nav aria-label="Main">
            {GROUPS.map((g) => {
              const list = items.filter((i) => i.group === g.key);
              if (!list.length) return null;
              return (
                <Stack key={g.key} gap={rail ? 6 : 2} mt={g.label ? (rail ? 8 : 16) : 8} align={rail ? "center" : undefined}>
                  {g.label && rail && <Divider w={32} aria-hidden />}
                  {g.label && !rail && (
                    <Text component="div" className="cp-overline" px={10} mb={4} style={{ color: C.lime }}>
                      {g.label}
                    </Text>
                  )}
                  {list.map((i) => (
                    <NavItem key={i.path} item={i} active={isActive(i.path)} rail={rail} onClick={close} />
                  ))}
                </Stack>
              );
            })}
          </nav>
        </AppShell.Section>
        {canSetup && !stixis && !rail && (
          <AppShell.Section>
            <SetupCard onOpen={close} />
          </AppShell.Section>
        )}
      </AppShell.Navbar>

      <AppShell.Main>
        <Box px={{ base: 16, sm: 24, lg: 32 }} pt={{ base: 20, sm: 28 }} pb={48} maw={1680} mx="auto">
          <Box className="cp-canvas">{children}</Box>
        </Box>
      </AppShell.Main>
      <CommandSearch
        opened={searching}
        onClose={() => setSearching(false)}
        me={me}
        pages={items}
        company={company}
      />
    </AppShell>
  );
}
