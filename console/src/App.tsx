import {
  Alert,
  Box,
  Button,
  Center,
  Divider,
  Group,
  Loader,
  Paper,
  PasswordInput,
  Stack,
  Text,
  TextInput,
  Title,
} from "@mantine/core";
import {
  IconActivity,
  IconAlertTriangle,
  IconBook2,
  IconBrowser,
  IconRobot,
  IconChartPie,
  IconBox,
  IconCash,
  IconChecklist,
  IconEye,
  IconUsers,
  IconUserCog,
  IconListCheck,
  IconLayoutDashboard,
  IconKey,
  IconLock,
  IconBuildingSkyscraper,
  IconPlugConnected,
  IconPower,
  IconRocket,
  IconScale,
  IconShieldCheck,
  IconBellRinging,
  type Icon,
} from "@tabler/icons-react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type ReactNode } from "react";
import {
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";

import {
  api,
  ApiError,
  getToken,
  redeemInvite,
  setCsrf,
  setToken,
  type AuthConfig,
  type Me,
  type SessionInfo,
  type Ticket,
} from "./api";
import { notifyError } from "./components/common";
import { Logo, Shell } from "./components/Shell";
import { C } from "./theme";
import { AlertsPage } from "./pages/Alerts";
import { ApprovalsPage } from "./pages/Approvals";
import { AuditPage } from "./pages/Audit";
import { BrowserUsagePage } from "./pages/BrowserUsage";
import { BudgetsPage } from "./pages/Budgets";
import { EventsPage } from "./pages/Events";
import { AiKeysPage } from "./pages/AiKeys";
import { CompaniesPage } from "./pages/Companies";
import { ReleasesPage } from "./pages/Releases";
import { StixisDashboardPage } from "./pages/StixisDashboard";
import { ConnectToolsPage } from "./pages/ConnectTools";
import { EnrollPage } from "./pages/Enroll";
import { KeysPage } from "./pages/Keys";
import { KillSwitchPage } from "./pages/KillSwitch";
import { AgentsPage } from "./pages/Agents";
import { CoveragePage } from "./pages/Coverage";
import { ObservedPage } from "./pages/Observed";
import { PolicyPage } from "./pages/Policy";
import { OverviewPage } from "./pages/Overview";
import { RegisterPage } from "./pages/Register";
import { RegistryPage } from "./pages/Registry";
import { SetupPage } from "./pages/Setup";
import { UsageBreakdownPage } from "./pages/UsageBreakdown";
import { UsersPage } from "./pages/Users";

interface NavItem {
  path: string;
  label: string;
  icon: Icon;
  group: string; // side menu group (see GROUPS in components/Shell)
  needs: string; // permission required to see the page
  element: JSX.Element;
  hidden?: boolean; // not in the side menu or search; links to the page still work
}

// The pages this dashboard shows, in menu order; the first is the landing page. Every other
// page stays in the code but is hidden from the menu and its address redirects to the
// landing page. To bring a page back, add its path here.
export const SHOWN_PATHS = [
  "/browser-usage", // landing page stays first
  "/",              // Overview
  "/activity",
  "/usage",         // Usage by…
  "/coverage",
  "/agents",
  "/observed",
  "/approvals",
  "/budgets",
  "/keys",
  "/ai-keys",
  "/connect",
  "/register",
  "/registry",
  "/policy",
  "/killswitch",
  "/alerts",
  "/audit",
  "/users",
  "/setup",
];

// Pages kept in the code but not shown in the menu. Remove a path here to show it again.
const HIDDEN_PATHS = ["/browser-usage"];

export const NAV: NavItem[] = [
  {
    path: "/",
    group: "main",
    label: "Overview",
    icon: IconLayoutDashboard,
    needs: "usage:read",
    element: <OverviewPage />,
  },
  {
    path: "/activity",
    group: "main",
    label: "Activity",
    icon: IconActivity,
    needs: "usage:read",
    element: <EventsPage />,
  },
  {
    path: "/usage",
    group: "main",
    label: "Usage",
    icon: IconUsers,
    needs: "usage:read",
    element: <UsageBreakdownPage />,
  },
  {
    path: "/browser-usage",
    group: "main",
    label: "Browser usage",
    icon: IconBrowser,
    needs: "usage:read",
    element: <BrowserUsagePage />,
  },
  {
    path: "/approvals",
    hidden: true,
    group: "governance",
    label: "Approvals",
    icon: IconChecklist,
    needs: "approval:decide",
    element: <ApprovalsPage />,
  },
  {
    path: "/policy",
    group: "governance",
    label: "Policy",
    icon: IconScale,
    needs: "usage:read",
    element: <PolicyPage />,
  },
  {
    path: "/budgets",
    group: "governance",
    label: "Budgets",
    icon: IconCash,
    needs: "budget:read",
    element: <BudgetsPage />,
  },
  {
    path: "/alerts",
    hidden: true,
    group: "governance",
    label: "Alerts",
    icon: IconBellRinging,
    needs: "usage:read",
    element: <AlertsPage />,
  },
  {
    path: "/killswitch",
    group: "governance",
    label: "Kill switch",
    icon: IconPower,
    needs: "usage:read",
    element: <KillSwitchPage />,
  },
  {
    path: "/register",
    group: "inventory",
    label: "AI Register",
    icon: IconBook2,
    needs: "register:read",
    element: <RegisterPage />,
  },
  {
    path: "/agents",
    group: "inventory",
    label: "Agents & systems",
    icon: IconRobot,
    needs: "register:read",
    element: <AgentsPage />,
  },
  {
    path: "/registry",
    group: "inventory",
    label: "Models & tools",
    icon: IconBox,
    needs: "register:read",
    element: <RegistryPage />,
  },
  {
    path: "/observed",
    hidden: true,
    group: "inventory",
    label: "Observed usage",
    icon: IconEye,
    needs: "usage:read",
    element: <ObservedPage />,
  },
  {
    path: "/coverage",
    group: "inventory",
    label: "Coverage",
    icon: IconChartPie,
    needs: "usage:read",
    element: <CoveragePage />,
  },
  {
    path: "/users",
    group: "access",
    label: "Users",
    icon: IconUserCog,
    needs: "keys:read",
    element: <UsersPage />,
  },
  {
    path: "/keys",
    group: "access",
    label: "Captain keys",
    icon: IconKey,
    needs: "keys:read",
    element: <KeysPage />,
  },
  {
    path: "/ai-keys",
    group: "access",
    label: "AI keys",
    icon: IconLock,
    needs: "register:read",
    element: <AiKeysPage />,
  },
  {
    path: "/connect",
    group: "access",
    label: "Connect your tools",
    icon: IconPlugConnected,
    needs: "register:read",
    element: <ConnectToolsPage />,
  },
  {
    // Opened from the address the desktop agent shows; never in the menu.
    path: "/enroll",
    group: "access",
    label: "Connect this computer",
    icon: IconPlugConnected,
    needs: "desktop:enroll",
    element: <EnrollPage />,
    hidden: true,
  },
  {
    path: "/audit",
    group: "reports",
    label: "Audit & reports",
    icon: IconShieldCheck,
    needs: "audit:read",
    element: <AuditPage />,
  },
  {
    path: "/setup",
    group: "company",
    label: "Setup",
    icon: IconListCheck,
    needs: "org:write",
    element: <SetupPage />,
  },
  {
    path: "/stixis",
    group: "main",
    label: "Dashboard (Stixis)",
    icon: IconBuildingSkyscraper,
    needs: "companies:read",
    element: <StixisDashboardPage />,
  },
  {
    path: "/companies",
    group: "main",
    label: "Companies (Stixis)",
    icon: IconBuildingSkyscraper,
    needs: "companies:read",
    element: <CompaniesPage />,
  },
  {
    path: "/releases",
    group: "main",
    label: "Releases (Stixis)",
    icon: IconRocket,
    needs: "companies:read",
    element: <ReleasesPage />,
  },
];

/** /accept-invite#token=…: a one-time org-admin invite. The token travels in the URL
 * fragment, so it never reaches server logs; it is posted once and removed from the URL. */
function AcceptInvite({ onDone }: { onDone: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const started = useRef(false);
  const nav = useNavigate();
  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const token =
      new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "";
    window.history.replaceState({}, "", "/accept-invite");
    redeemInvite(token)
      .then((s) => {
        // An org admin's first sign-in lands on the setup checklist; everyone else on home.
        nav(s.permissions.includes("org:write") ? "/setup" : "/", {
          replace: true,
        });
        onDone();
      })
      .catch((e: unknown) =>
        setError(
          e instanceof ApiError
            ? e.message
            : "This sign-in link could not be used.",
        ),
      );
  }, [nav, onDone]);
  return error ? (
    <AuthFrame>
      <Stack>
        <Title order={3}>Sign-in link not accepted</Title>
        <Alert color="red" icon={<IconAlertTriangle size={16} />} role="alert">
          {error}
        </Alert>
        <Button component="a" href="/" variant="default">
          Go to sign-in
        </Button>
      </Stack>
    </AuthFrame>
  ) : (
    <Center mih="100vh" bg={C.page}>
      <Loader aria-label="Signing you in" size="sm" />
    </Center>
  );
}

/** The sign-in screens: the logo above a centred card on the page colour. */
function AuthFrame({ children, footer }: { children: ReactNode; footer?: ReactNode }) {
  return (
    <Center mih="100vh" bg={C.page} px={16} py={40}>
      <Box w={420} maw="100%">
        <Group gap={10} justify="center" mb={24}>
          <Logo size={36} />
          <Text fz={22} fw={600} style={{ letterSpacing: "-0.01em" }}>
            Captain
          </Text>
        </Group>
        <Paper withBorder shadow="md" p={32}>
          {children}
        </Paper>
        {footer && (
          <Text fz={12} c="dimmed" ta="center" mt={20} px={12}>
            {footer}
          </Text>
        )}
      </Box>
    </Center>
  );
}

/** The Stixis console (control plane) menu: only what a Stixis super admin needs. */
const STIXIS_MENU = [
  { path: "/stixis", label: "Dashboard", group: "main" },
  { path: "/companies", label: "Companies", group: "main" },
  { path: "/releases", label: "Releases", group: "main" },
  { path: "/users", label: "Stixis staff", group: "access" },
  { path: "/audit", label: "Audit", group: "reports" },
];

const ROLE_LABELS: Record<string, string> = {
  "platform-admin": "Platform admin",
  visitor: "Visitor",
  "org-admin": "Org admin",
  admin: "Admin",
  approver: "Approver",
  auditor: "Auditor",
  finops: "Finance",
  viewer: "Viewer",
  content_reviewer: "Content reviewer",
};

/** Roles in plain words. On the Stixis console only the platform role matters. */
export function roleText(roles: string[], stixis: boolean): string {
  if (stixis && roles.includes("platform-admin")) return "Platform admin";
  return roles.map((r) => ROLE_LABELS[r] ?? r).join(", ");
}

/** True on Stixis's control plane (CAPTAIN_CONTROL_PLANE=1), from the public auth config. */
export function useStixis(): boolean {
  const q = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api.get<AuthConfig>("/auth/config"),
    staleTime: Infinity,
  });
  return !!q.data?.stixis_console;
}

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async (): Promise<Me> => {
      if (getToken()) return api.get<Me>("/me"); // dev token
      const s = await api.get<SessionInfo>("/auth/session"); // SSO session cookie
      setCsrf(s.csrf_token);
      return s;
    },
    retry: false,
  });
}

export function can(me: Me | undefined, permission: string): boolean {
  return !!me?.permissions.includes(permission);
}

const SSO_ERRORS: Record<string, string> = {
  no_role:
    "You signed in, but no Captain role is assigned to your groups. Ask your administrator for access.",
  denied: "Sign-in was cancelled or denied at your identity provider.",
  state:
    "The sign-in session expired or could not be verified. Please try again.",
  groups_overage:
    "You belong to too many groups for the sign-in token. Ask your administrator to send Captain app roles, or only the Captain groups.",
  failed:
    "Single sign-on could not be completed. Please try again, or contact your administrator.",
};

/** Companies without SSO: a one-time sign-in link by email (15 minutes, single use). */
function EmailLinkForm() {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [sent, setSent] = useState<string | null>(null);
  return sent ? (
    <Alert color="green" title="Check your email">
      {sent}
    </Alert>
  ) : (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        try {
          const r = await api.post<{ status: string }>("/auth/email-link", {
            email: email.trim(),
          });
          setSent(r.status);
        } catch (err) {
          notifyError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Stack gap="xs">
        <TextInput
          label="Work email"
          type="email"
          placeholder="you@company.com"
          value={email}
          onChange={(e) => setEmail(e.currentTarget.value)}
          required
        />
        <Button
          type="submit"
          loading={busy}
          disabled={!/^[^@s]+@[^@s]+.[^@s]+$/.test(email.trim())}
        >
          Email me a sign-in link
        </Button>
      </Stack>
    </form>
  );
}

/** Stixis staff: email and password. Every wrong answer reads the same. */
/** What was typed on the sign-in form, kept while the person moves around the app and comes
 *  back. The email is also kept for the browser tab; the password is held in memory only (never
 *  written to storage), so a reload clears it. */
const EMAIL_KEY = "captain.signin.email";
const draft = { email: "", password: "" };
function draftEmail(): string {
  if (!draft.email) draft.email = sessionStorage.getItem(EMAIL_KEY) ?? "";
  return draft.email;
}

function PasswordForm({ onSignedIn }: { onSignedIn: () => void }) {
  const nav = useNavigate();
  const [email, setEmailState] = useState(draftEmail);
  const [password, setPasswordState] = useState(() => draft.password);
  const [busy, setBusy] = useState(false);
  const setEmail = (v: string) => {
    draft.email = v;
    sessionStorage.setItem(EMAIL_KEY, v);
    setEmailState(v);
  };
  const setPassword = (v: string) => {
    draft.password = v;
    setPasswordState(v);
  };
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        try {
          const s = await api.post<SessionInfo>("/auth/password", {
            email: email.trim(),
            password,
          });
          setCsrf(s.csrf_token);
          setPassword("");
          // Always start from the dashboard, not the page the address bar happened to hold.
          nav("/", { replace: true });
          onSignedIn();
        } catch (err) {
          notifyError(err);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Stack gap="xs">
        <TextInput
          label="Email"
          type="email"
          autoComplete="username"
          placeholder="you@stixis.com"
          value={email}
          onChange={(e) => setEmail(e.currentTarget.value)}
          required
        />
        <PasswordInput
          label="Password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.currentTarget.value)}
          required
        />
        <Button type="submit" loading={busy} disabled={!email.trim() || !password}>
          Sign in
        </Button>
      </Stack>
    </form>
  );
}

function Login({ onSignedIn }: { onSignedIn: () => void }) {
  const [token, setTok] = useState("");
  const [busy, setBusy] = useState(false);
  const cfg = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api.get<AuthConfig>("/auth/config"),
    retry: 1,
  });
  const [ssoError] = useState(() => {
    const code = new URLSearchParams(window.location.search).get("sso_error");
    if (code) window.history.replaceState({}, "", window.location.pathname); // keep the URL clean
    return code ? (SSO_ERRORS[code] ?? SSO_ERRORS.failed) : null;
  });
  const stixisCfg = !!cfg.data?.stixis_console;
  return (
    <AuthFrame
      footer={
        stixisCfg
          ? undefined // Stixis staff: that notice is about a company's own AI use
          : "Captain records who used AI, what was decided and what it cost. The AI's answers are never stored; the text of each request is kept, masked, for 30 days."
      }
    >
      <Stack gap="lg">
        <div>
          <Title order={2} fz={22} lh="30px">
            {stixisCfg ? "Sign in to the Stixis console" : "Sign in to Captain"}
          </Title>
          <Text c="dimmed" mt={4}>
            Central control for AI governance
          </Text>
        </div>
        {ssoError && (
          <Alert color="red" icon={<IconAlertTriangle size={16} />} role="alert">
            {ssoError}
          </Alert>
        )}
        {cfg.isLoading ? (
          <Center py="md">
            <Loader size="sm" aria-label="Loading" />
          </Center>
        ) : (
          <>
            {cfg.data?.password && <PasswordForm onSignedIn={onSignedIn} />}
            {cfg.data?.email_link && <EmailLinkForm />}
            {(cfg.data?.sso || (!cfg.data?.email_link && !cfg.data?.password)) && (
              <Button
                component="a"
                href="/admin/v1/auth/login"
                size="md"
                disabled={!cfg.data?.sso}
                variant={cfg.data?.sso ? "filled" : "default"}
                title={cfg.data?.sso ? undefined : "SSO is not configured (CAPTAIN_ADMIN_OIDC)"}
              >
                Sign in with SSO
              </Button>
            )}
            {(cfg.data?.dev_token || cfg.data?.admin_key) && (
              <>
                <Divider
                  label={cfg.data?.admin_key ? "Stixis admin key" : "Development only"}
                  labelPosition="center"
                />
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    setBusy(true);
                    setToken(token.trim());
                    try {
                      await api.get<Me>("/me");
                      onSignedIn();
                    } catch (err) {
                      setToken(null);
                      notifyError(err);
                    } finally {
                      setBusy(false);
                    }
                  }}
                >
                  <Stack gap="sm">
                    <PasswordInput
                      label={cfg.data?.admin_key ? "Admin key" : "Dev admin token"}
                      description={
                        cfg.data?.admin_key
                          ? "The Stixis super admin key (CAPTAIN_PLATFORM_ADMIN_KEY)"
                          : "Accepted from this machine only"
                      }
                      value={token}
                      onChange={(e) => setTok(e.currentTarget.value)}
                      required
                    />
                    <Button type="submit" variant="default" loading={busy} disabled={token.trim().length < 32}>
                      Sign in with token
                    </Button>
                  </Stack>
                </form>
              </>
            )}
            {cfg.data && !cfg.data.sso && !cfg.data.dev_token && !cfg.data.admin_key && !cfg.data.email_link && !cfg.data.password && (
              <Alert color="red" icon={<IconAlertTriangle size={16} />}>
                No sign-in method is configured on the server.
              </Alert>
            )}
          </>
        )}
      </Stack>
    </AuthFrame>
  );
}

export function App() {
  const qc = useQueryClient();
  const me = useMe();
  const authCfg = useQuery({
    queryKey: ["auth-config"],
    queryFn: () => api.get<AuthConfig>("/auth/config"),
    staleTime: Infinity,
  });
  const stixis = !!authCfg.data?.stixis_console;
  const stixisLoading = authCfg.isLoading;
  const loc = useLocation();
  const approvalsOk = can(me.data, "approval:decide") || can(me.data, "audit:read");
  const pending = useQuery({
    queryKey: ["approvals", "PENDING"],
    queryFn: () => api.get<Ticket[]>("/approvals?state=PENDING"),
    enabled: !!me.data && !stixis && approvalsOk,
    refetchInterval: 60_000,
  });

  if (loc.pathname === "/accept-invite")
    return (
      <AcceptInvite
        onDone={() => void qc.invalidateQueries({ queryKey: ["me"] })}
      />
    );
  if (me.error instanceof ApiError && me.error.status === 401)
    return (
      <Login
        onSignedIn={() => void qc.invalidateQueries({ queryKey: ["me"] })}
      />
    );
  if (me.isLoading || !me.data || stixisLoading)
    return (
      <Center mih="100vh" bg={C.page}>
        <Loader aria-label="Loading" size="sm" />
      </Center>
    );
  const allowed = NAV.filter(
    (n) =>
      !HIDDEN_PATHS.includes(n.path) &&
      (can(me.data, n.needs) ||
        (n.path === "/approvals" && can(me.data, "audit:read"))),
  );
  // Stixis console (control plane): only what a Stixis super admin needs. Everything else
  // governs a company's own AI use and lives in that company's Captain.
  const visible = stixis
    ? STIXIS_MENU.flatMap(({ path, label, group }) =>
        allowed.filter((n) => n.path === path).map((n) => ({ ...n, label, group })),
      )
    : allowed;
  const waiting = (pending.data ?? []).filter((t) => t.state === "PENDING").length;
  return (
    <Shell
      me={me.data}
      roleLabel={roleText(me.data.roles, stixis)}
      stixis={stixis}
      canSetup={can(me.data, "org:write") && visible.some((n) => n.path === "/setup")}
      items={visible.filter((n) => !n.hidden).map((n) => ({
        path: n.path,
        label: n.label,
        icon: n.icon as Icon,
        group: n.group,
        count: n.path === "/approvals" ? waiting : null,
      }))}
      onSignOut={async () => {
        try {
          if (!getToken()) await api.post("/auth/logout"); // ends the server-side SSO session
        } catch {
          /* already signed out */
        }
        setToken(null);
        setCsrf(null);
        // reset (not clear): the mounted "me" query refetches, gets 401 and the
        // app shows the sign-in screen; all cached data from the session is dropped.
        await qc.resetQueries();
      }}
    >
      <Routes>
        {visible.map((n) => (
          <Route key={n.path} path={n.path} element={n.element} />
        ))}
        <Route
          path="*"
          element={<Navigate to={visible[0]?.path ?? "/"} replace />}
        />
      </Routes>
    </Shell>
  );
}
