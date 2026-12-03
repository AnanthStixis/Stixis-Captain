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
  Menu,
  ScrollArea,
  Stack,
  Text,
  UnstyledButton,
} from "@mantine/core";
import { useDisclosure, useHotkeys, useOs } from "@mantine/hooks";
import { IconChevronRight, IconHelp, IconListCheck, IconLogout, IconPlugConnected, IconSearch, type Icon } from "@tabler/icons-react";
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
      <rect width="32" height="32" rx="8" fill={C.accent} />
      <path d="M16 6.5l8 2.7v6.3c0 5.3-3.5 8.8-8 10.6c-4.5-1.8-8-5.3-8-10.6V9.2z" fill="#fff" />
    </svg>
  );
}

function NavItem({ item, active, onClick }: { item: ShellItem; active: boolean; onClick: () => void }) {
  const I = item.icon;
  return (
    <UnstyledButton
      component={Link}
      to={item.path}
      onClick={onClick}
      aria-current={active ? "page" : undefined}
      className="cp-nav-item"
      data-active={active || undefined}
    >
      <I size={18} stroke={1.8} aria-hidden style={{ flex: "none" }} />
      <span style={{ flex: 1, minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{item.label}</span>
      {!!item.count && (
        <span className="cp-nav-count tnum" aria-label={`${item.count} waiting`}>
          {item.count > 99 ? "99+" : item.count}
        </span>
      )}
    </UnstyledButton>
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
    <Box m={12} p={14} style={{ border: `1px solid ${C.line}`, borderRadius: 12, background: C.subtle }}>
      <Group justify="space-between" gap={6} wrap="nowrap">
        <Text size="sm" fw={600}>
          Finish setup
        </Text>
        <Text fz={12} c="dimmed" className="tnum">
          {done} of {steps.length}
        </Text>
      </Group>
      <Meter value={(done / steps.length) * 100} warnAt={101} label={`Setup ${done} of ${steps.length} steps done`} height={6} />
      <Button component={Link} to="/setup" onClick={onOpen} size="xs" variant="light" fullWidth mt={12} rightSection={<IconChevronRight size={14} />}>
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
      header={{ height: 64 }}
      navbar={{ width: 256, breakpoint: "lg", collapsed: { mobile: !opened } }}
      padding={0}
      styles={{
        main: { background: C.page },
        header: { borderBottom: `1px solid ${C.line}` },
        navbar: { borderRight: `1px solid ${C.line}` },
      }}
    >
      <AppShell.Header>
        <Group h="100%" px={{ base: 12, sm: 24 }} gap="sm" wrap="nowrap">
          <Burger opened={opened} onClick={toggle} hiddenFrom="lg" size="sm" aria-label={opened ? "Close menu" : "Open menu"} />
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
            <IconSearch size={18} stroke={1.8} aria-hidden style={{ color: "#667085", flex: "none" }} />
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
        <Group h={64} px={20} gap={10} wrap="nowrap" style={{ flex: "none" }}>
          <Logo />
          <Text fz={18} fw={600} style={{ letterSpacing: "-0.01em" }}>
            Captain
          </Text>
          <Box style={{ flex: 1 }} />
          <Burger opened={opened} onClick={close} hiddenFrom="lg" size="sm" aria-label="Close menu" />
        </Group>
        <Group mx={12} mb={4} p={10} gap={10} wrap="nowrap" style={{ border: `1px solid ${C.line}`, borderRadius: 10, flex: "none" }}>
          <span className="cp-avatar" style={{ borderRadius: 8, background: stixis ? "#F8EEFC" : C.accentSoft, color: stixis ? "#862E9C" : C.accentHover }}>
            {initials(company)}
          </span>
          <Box miw={0}>
            <Text size="sm" fw={600} truncate lh="18px">
              {company}
            </Text>
            <Text fz={12} c="dimmed" lh="16px">
              {stixis ? "Platform console" : "Company console"}
            </Text>
          </Box>
        </Group>
        <AppShell.Section grow component={ScrollArea} px={12} pb={8}>
          <nav aria-label="Main">
            {GROUPS.map((g) => {
              const list = items.filter((i) => i.group === g.key);
              if (!list.length) return null;
              return (
                <Stack key={g.key} gap={2} mt={g.label ? 16 : 8}>
                  {g.label && (
                    <Text component="div" className="cp-overline" px={10} mb={4}>
                      {g.label}
                    </Text>
                  )}
                  {list.map((i) => (
                    <NavItem key={i.path} item={i} active={isActive(i.path)} onClick={close} />
                  ))}
                </Stack>
              );
            })}
          </nav>
        </AppShell.Section>
        {canSetup && !stixis && (
          <AppShell.Section>
            <SetupCard onOpen={close} />
          </AppShell.Section>
        )}
      </AppShell.Navbar>

      <AppShell.Main>
        <Box px={{ base: 16, sm: 24, lg: 32 }} pt={{ base: 20, sm: 28 }} pb={48} maw={1680} mx="auto">
          {children}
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
